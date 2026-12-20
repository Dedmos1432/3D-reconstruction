"""Дисковая очередь M3. Один процесс Uvicorn, один вычислительный поток."""

import hashlib
import json
import logging
import re
import time
from pathlib import Path
from queue import Empty, Queue
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from typing import BinaryIO

from .jpeg import MAX_PHOTOS, copy_original, read_jpeg, same_bytes
from .reconstruction.models import PhotoInput, PipelineError, RunConfig
from .reconstruction.pipeline import current_stage, process_run, save_json

logger = logging.getLogger(__name__)

STAGES = {
    "preparation": "PREPARATION",
    "matching": "MATCHING",
    "sfm": "SFM",
    "undistortion": "MVS",
    "conversion": "MVS",
    "depth": "MVS",
    "consistency": "MVS",
    "fusion": "MVS",
    "filtering": "MVS",
    "mesh": "MESH_GENERATION",
    "texturing": "MESH_GENERATION",
    "packaging": "SAVING",
    "validation": "SAVING",
}


class JobError(Exception):
    def __init__(self, status: int, code: str, message: str, action: str):
        super().__init__(message)
        self.status = status
        self.error = {"code": code, "message": message, "action": action}


def check_id(value: str):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", value) or re.fullmatch(
        r"con|prn|aux|nul|com[0-9]|lpt[0-9]", value, re.IGNORECASE
    ):
        raise JobError(
            422,
            "invalid_id",
            "Недопустимый идентификатор.",
            "Используйте латинские буквы, цифры, дефис и подчёркивание.",
        )


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def store_jpeg(stream: BinaryIO, target: Path) -> str:
    try:
        digest = copy_original(stream, target)
        read_jpeg(target).close()
        return digest
    except PipelineError as exc:
        error = exc.error
        raise JobError(422, error["code"], error["message"], error["action"]) from exc


def failure_report(status: dict, error: dict):
    status.update(status="ERROR", error=error)
    status["unusedPhotos"] = [
        {"photoId": key, "reason": error["message"]}
        for key in status["photoIds"]
        if key not in status["usedPhotoIds"]
    ]


def finish(folder: Path, status: dict, result: dict):
    if result["runId"] != status["runId"]:
        raise ValueError("Ответ другого запуска.")
    ids = {f"p{i:06d}": key for i, key in enumerate(status["photoIds"], 1)}
    used = set(result.get("registered", []))
    reasons = {row["photo_id"]: row["reason"] for row in result.get("unregistered", [])}
    error = result.get("error")
    status.update(
        currentStage=STAGES.get(result["stage"], status["currentStage"]),
        usedPhotoIds=[ids[k] for k in sorted(used)],
        unusedPhotos=[
            {
                "photoId": key,
                "reason": reasons.get(k)
                or (error["message"] if error else "Камера не зарегистрирована."),
            }
            for k, key in ids.items()
            if k not in used
        ],
    )
    if result["status"] == "error":
        status.update(status="ERROR", error=error)
        return
    path = folder / "model.glb"
    if (
        result["status"] != "success"
        or result["model"] != "model.glb"
        or len(used) < 3
        or path.stat().st_size != result["stats"]["glb"]["bytes"]
    ):
        raise ValueError("Нет проверенного результата.")
    with path.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    status.update(
        status="READY",
        currentStage="SAVING",
        modelSha256=checksum,
        modelUrl=f"/api/reconstructions/{folder.name}/model",
    )


class JobQueue:
    def __init__(self, work: Path, capacity: int = 4):
        self.root = work / "jobs"
        self.root.mkdir(parents=True, exist_ok=True)
        self.pending = Queue(maxsize=capacity)
        self.lock = Lock()
        self.stopping = Event()
        self.thread = Thread(target=self._serve, daemon=True, name="reconstruction")

    def start(self):
        queued = []
        for path in self.root.glob("*/status.json"):
            status = read_json(path)
            if status["status"] == "QUEUED":
                queued.append((status["createdAt"], path.parent))
            elif status["status"] == "PROCESSING":
                # Не создаём второй процесс после прерывания нативного вычисления.
                try:
                    finish(path.parent, status, read_json(path.parent / "result.json"))
                except (OSError, ValueError, KeyError, TypeError):
                    failure_report(
                        status,
                        {
                            "code": "interrupted",
                            "message": "Сервер перезапущен во время обработки.",
                            "action": "Запустите реконструкцию повторно.",
                        },
                    )
                save_json(path, status)
        self.thread.start()
        for _, folder in sorted(queued):
            self.pending.put(folder)

    def close(self):
        self.stopping.set()
        self.thread.join()

    def submit(
        self,
        project: str,
        run: str,
        ids: list[str],
        files: list[BinaryIO],
        config: RunConfig,
    ):
        for key in (project, run, *ids):
            check_id(key)
        if (
            not 3 <= len(ids) <= MAX_PHOTOS
            or len(ids) != len(files)
            or len(set(ids)) != len(ids)
        ):
            raise JobError(
                422,
                "invalid_set",
                "Неверный состав запуска.",
                "Передайте от 3 до 80 разных снимков с уникальными идентификаторами.",
            )
        with TemporaryDirectory(dir=self.root.parent) as temporary:
            incoming = Path(temporary) / run
            inputs = incoming / "inputs"
            inputs.mkdir(parents=True)
            hashes = []
            seen: dict[str, list[Path]] = {}
            for i, file in enumerate(files):
                path = inputs / f"{i}.jpg"
                digest = store_jpeg(file, path)
                matches = seen.setdefault(digest, [])
                if any(same_bytes(path, other) for other in matches):
                    raise JobError(
                        422,
                        "duplicate_input",
                        "Снимки повторяются.",
                        "Добавьте другие ракурсы.",
                    )
                matches.append(path)
                hashes.append(digest)
            manifest = {
                "projectId": project,
                "runId": run,
                "config": config.model_dump(),
                "hashes": dict(zip(ids, hashes, strict=True)),
            }
            folder = self.root / run
            with self.lock:
                if folder.exists():
                    if read_json(folder / "request.json") != manifest:
                        raise JobError(
                            409,
                            "run_conflict",
                            "Этот запуск связан с другими данными.",
                            "Создайте новый запуск.",
                        )
                    return
                if self.pending.full():
                    raise JobError(
                        429,
                        "queue_full",
                        "Очередь вычислений заполнена.",
                        "Повторите запрос позже.",
                    )
                save_json(incoming / "request.json", manifest)
                save_json(
                    incoming / "status.json",
                    {
                        "projectId": project,
                        "runId": run,
                        "photoIds": ids,
                        "createdAt": time.time_ns(),
                        "status": "QUEUED",
                        "currentStage": None,
                        "error": None,
                        "usedPhotoIds": [],
                        "unusedPhotos": [],
                        "modelSha256": None,
                        "modelUrl": None,
                    },
                )
                # На момент публикации все исходники уже принадлежат запуску.
                incoming.rename(folder)
                self.pending.put_nowait(folder)

    def status(self, run: str) -> dict:
        check_id(run)
        folder = self.root / run
        try:
            status = read_json(folder / "status.json")
        except FileNotFoundError:
            status = None
        if not status or status["runId"] != run:
            raise JobError(
                404,
                "not_found",
                "Запуск не найден.",
                "Проверьте сервер и идентификатор запуска.",
            )
        if status["status"] == "PROCESSING":
            status["currentStage"] = STAGES.get(
                current_stage(folder, "preparation"), "PREPARATION"
            )
        return status

    def _serve(self):
        while not self.stopping.is_set():
            try:
                folder = self.pending.get(timeout=0.3)
            except Empty:
                continue
            try:
                self._compute(folder)
            except Exception:
                logger.exception("Ошибка хранения данных запуска %s", folder.name)
            finally:
                self.pending.task_done()

    def _compute(self, folder):
        path = folder / "status.json"
        status = read_json(path)
        if status["status"] != "QUEUED":
            return
        status.update(status="PROCESSING", currentStage="PREPARATION")
        save_json(path, status)
        try:
            manifest = read_json(folder / "request.json")
            photos = [
                PhotoInput(f"{key}.jpg", folder / "inputs" / f"{i}.jpg")
                for i, key in enumerate(status["photoIds"])
            ]
            result = process_run(
                folder, photos, RunConfig(**manifest["config"]), full=True
            )
            finish(folder, status, result)
        except Exception:
            logger.exception("Не удалось завершить запуск %s", folder.name)
            failure_report(
                status,
                {
                    "code": "processing_failed",
                    "message": "Не удалось завершить серверную обработку.",
                    "action": "Проверьте сервер и повторите запуск.",
                },
            )
        save_json(path, status)
