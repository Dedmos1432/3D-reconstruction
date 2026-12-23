"""M3. FastAPI публикует задания в SQLite. Один дочерний процесс выбирает их по порядку."""

import json
import logging
import multiprocessing
import os
import signal as signals
import sqlite3
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO

from . import deletion
from .calculation import bind_windows_job, calculate
from .errors import JobError, check_id, conflict, invalid_set, missing_run
from .jpeg import copy_original, read_jpeg, same_bytes
from .reconstruction.glb import validate_glb
from .reconstruction.models import PipelineError, RunConfig
from .reconstruction.pipeline import process_run
from .reconstruction.workspace import save_json
from .runs import RunStore, check_selection

logger = logging.getLogger(__name__)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def interrupted():
    return {
        "code": "interrupted",
        "message": "Расчёт прерван до сохранения итогового отчёта.",
        "action": "Запустите реконструкцию повторно.",
    }


def connectivity_error(result, keys):
    """Номера в тексте соответствуют порядку миниатюр в составе запуска."""
    groups = result["components"]
    isolated = result["isolated"]
    numbers = {key: str(i) for i, key in enumerate(keys, 1)}
    lines = ["Снимки не образуют одну связанную серию."]
    if result["passNumber"] == 2:
        lines.append("Повторная проверка при повышенном разрешении не помогла.")
    for index, group in enumerate(groups, 1):
        lines.append(
            f"Группа {index} — кадры " + ", ".join(numbers[i] for i in group) + "."
        )
    if isolated:
        lines.append("Без связей — " + ", ".join(numbers[i] for i in isolated) + ".")
    details = result["error"]["details"]
    return {
        **result["error"],
        "message": "\n".join(lines),
        "details": {
            "passNumber": result["passNumber"],
            "components": [[keys[i] for i in group] for group in groups],
            "isolated": [keys[i] for i in isolated],
            "excluded": [
                {
                    "photoId": keys[item["id"]],
                    "reason": item["reason"],
                    "code": item["code"],
                }
                for item in details.get("excluded", [])
            ],
        },
    }


def finish(store: RunStore, run: str, result: dict):
    state = store.status(run)
    if (
        result["runId"] != run
        or state["passNumber"] != result["passNumber"]
        or result.get("projectId", state["projectId"]) != state["projectId"]
    ):
        raise conflict()
    if state["status"] in ("READY", "ERROR"):
        return state["modelId"]
    if state["status"] != "PROCESSING":
        raise conflict()
    keys = {f"p{i:06d}": key for i, key in enumerate(state["photoIds"], 1)}
    used = {keys[key] for key in result.get("registered", [])}
    reasons = {keys[p["photo_id"]]: p["reason"] for p in result.get("unregistered", [])}
    if result["status"] == "error":
        error = result["error"]
        if not all(
            isinstance(error[k], str) and error[k].strip()
            for k in ("code", "message", "action")
        ):
            raise ValueError("Неполное описание отказа.")
        if error["code"] == "insufficient_connectivity":
            error = connectivity_error(result, keys)
        elif error.get("details", {}).get("photo_ids"):
            details = dict(error["details"])
            ids = details.pop("photo_ids")
            details.update(
                photoIds=[keys[key] for key in ids if key in keys],
                passNumber=state["passNumber"],
            )
            error = {**error, "details": details}
        elif error.get("details", {}).get("photo_id") in keys:
            details = dict(error["details"])
            local = details.pop("photo_id")
            details.update(photoId=keys[local], passNumber=state["passNumber"])
            error = {**error, "details": details}
        unused = {
            k: reasons.get(k, error["message"]) for k in keys.values() if k not in used
        }
        error = with_frames(store, state, error)
        store.complete(run, used=used, unused=unused, error=error)
        store.discard_unregistered(run, state["passNumber"])
        return None
    if (
        result["status"] != "success"
        or result["model"] != "model.glb"
        or result["stage"] != "validation"
        or len(used) < 3
        or state["currentStage"] != "SAVING"
        or not isinstance(result["modelSha256"], str)
        or len(result["modelSha256"]) != 64
        or [(im["id"], im["photo_id"]) for im in result["images"]] != list(keys.items())
    ):
        raise ValueError("Нет проверенного результата.")
    path = store.folder(run, state["passNumber"]) / "model.glb"
    if path.resolve() != path:
        raise conflict()
    for attempt in range(2):
        # После потери подтверждения читаем состояние до повтора записи.
        try:
            glb = validate_glb(path, expected_sha256=result["modelSha256"])
            if glb != result["stats"]["glb"]:
                raise PipelineError(
                    "invalid_glb",
                    "Данные GLB и отчёт не совпали.",
                    "Проверьте файлы запуска и повторите построение.",
                )
        except PipelineError as exc:
            details = exc.error["details"]
            details.update(passNumber=state["passNumber"], photoIds=sorted(used))
            store.complete(run, used=used, unused=reasons, error=exc.error)
            store.discard_unregistered(run, state["passNumber"])
            return None
        try:
            store.complete(
                run,
                used=used,
                unused=reasons,
                model={
                    "file": path,
                    "size": glb["bytes"],
                    "sha256": result["modelSha256"],
                    "mesh_check": result["stats"]["mesh_check"],
                    "project": state["projectId"],
                },
            )
        except (sqlite3.OperationalError, OSError):
            current = store.status(run, state["projectId"])
            if current["status"] == "PROCESSING":
                if not attempt:
                    continue
                raise sqlite3.OperationalError("Не подтверждена регистрация модели.")
            if current["status"] != "READY":
                raise
        current = store.status(run, state["projectId"])
        if current["status"] != "READY" or current["modelId"] is None:
            raise conflict()
        return current["modelId"]


def with_frames(store, state, error):
    # После аварии CLI состав камер может сохраниться в отчёте SfM.
    details = error.get("details", {})
    if "photoIds" in details or "photoId" in details:
        return error
    run, number = state["runId"], state["passNumber"]
    try:
        sparse = read_json(store.folder(run, number) / "sfm.json")
        if sparse["runId"] != run or sparse["passNumber"] != number:
            return error
        registered = set(sparse["registered"])
        ids = [
            key
            for i, key in enumerate(state["photoIds"], 1)
            if f"p{i:06d}" in registered
        ]
        if ids and len(ids) == len(registered):
            return {
                **error,
                "details": {**details, "photoIds": ids, "passNumber": number},
            }
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return error


def fail_job(store, run, error):
    state = store.status(run)
    if state["status"] == "PROCESSING":
        store.fail(run, with_frames(store, state, error))
    store.discard_unregistered(run, state["passNumber"])


def execute_job(store, run):
    try:
        folder = store.folder(run, store.status(run)["passNumber"])
        folder.mkdir(parents=True)
        photos, config = store.inputs(run)
        result = process_run(folder, photos, config, full=True, managed=True)
        finish(store, run, result)
    except sqlite3.OperationalError:
        # БД временно недоступна. После восстановления читаем отчёт с диска.
        raise
    except JobError as exc:
        fail_job(store, run, exc.error)
    except OSError:
        fail_job(
            store,
            run,
            {
                "code": "storage_error",
                "message": "Сервер не смог прочитать или записать файлы запуска.",
                "action": "Проверьте доступ к файлам и свободное место.",
            },
        )
    except Exception:
        logger.exception("Не удалось завершить запуск %s", run)
        fail_job(
            store,
            run,
            {
                "code": "processing_failed",
                "message": "Не удалось завершить серверную обработку.",
                "action": "Проверьте хранилище и повторите запуск.",
            },
        )


def recover_job(store, run):
    try:
        folder = store.folder(run, store.status(run)["passNumber"])
        finish(store, run, read_json(folder / "result.json"))
    except FileNotFoundError:
        fail_job(store, run, interrupted())
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, JobError):
        fail_job(
            store,
            run,
            {
                "code": "invalid_report",
                "message": "Повреждён отчёт вычислений.",
                "action": "Проверьте хранилище и повторите построение.",
            },
        )
    except OSError:
        fail_job(
            store,
            run,
            {
                "code": "storage_error",
                "message": "Не удалось прочитать отчёт вычислений.",
                "action": "Проверьте доступ к файлам и свободное место.",
            },
        )


def supervise(store, run):
    project = store.status(run)["projectId"]
    child = multiprocessing.get_context("spawn").Process(
        target=calculate, args=(store.work, run)
    )
    child.start()
    while child.is_alive():
        child.join(0.25)
        if not child.is_alive():
            break
        try:
            if deletion.deleted(store, project):
                if os.name == "nt":
                    child.kill()
                else:
                    try:
                        os.killpg(child.pid, signals.SIGKILL)
                    except ProcessLookupError:
                        child.kill()  # Ещё не успел вызвать setsid.
                child.join()
                break
            deletion.clean(store, active=project)
        except (sqlite3.Error, OSError):
            logger.exception("Не удалось проверить очередь удаления")
    child.close()


def stopping(stop, timeout=0):
    try:
        return stop.poll(timeout)
    except (BrokenPipeError, EOFError):
        return True


def serve(work, stop):
    if os.name == "nt":
        bind_windows_job()
    store = RunStore(work, initialize=False)
    while not stopping(stop):
        try:
            deletion.clean(store)
            # Единственный worker. Здесь нет ещё выполняющегося расчёта.
            for pending in store.processing():
                recover_job(store, pending)
            run = store.claim()
            if run is None:
                stopping(stop, 0.25)
            else:
                supervise(store, run)
        except JobError:
            continue  # Проект удалён после выбора задания.
        except (OSError, sqlite3.Error):
            logger.exception("Не удалось обновить очередь заданий")
            stopping(stop, 1)


class JobQueue:
    def __init__(self, work: Path, capacity: int = 4):
        self.store = RunStore(work)
        self.root = self.store.root
        self.capacity = capacity
        self.ctx = multiprocessing.get_context("spawn")
        self.stop = threading.Event()
        self.monitor = None
        self.process = None

    def start(self):
        # Повторно не вычисляем прерванный запуск. Готовый отчёт можно
        # зарегистрировать после перезапуска, если файл всё ещё совпадает.
        for run in self.store.processing():
            try:
                recover_job(self.store, run)
            except sqlite3.OperationalError:
                break  # Повторит единственный worker после восстановления БД.
        self._recover_legacy()
        self._spawn()
        self.monitor = threading.Thread(target=self._watch, daemon=True)
        self.monitor.start()

    def _spawn(self):
        # После аварии не переиспользуем блокировки завершённого процесса.
        receiver, sender = self.ctx.Pipe(duplex=False)
        process = self.ctx.Process(
            target=serve, args=(self.store.work, receiver), name="reconstruction-queue"
        )
        with receiver:
            process.start()
        self.sender = sender
        self.process = process

    def _watch(self):
        while True:
            self.process.join()
            self.sender.close()
            while not self.stop.wait(1):
                try:
                    self._spawn()
                    break
                except OSError:
                    logger.exception("Не удалось перезапустить обработчик")
            else:
                return
            if self.stop.is_set():
                self.sender.close()

    def close(self):
        self.stop.set()
        if self.monitor:
            self.sender.close()
            self.monitor.join()

    def wait_idle(self, timeout=300):
        deadline = time.monotonic() + timeout
        while self.store.count():
            if time.monotonic() >= deadline:
                raise TimeoutError("Очередь вычислений не завершила работу.")
            time.sleep(0.1)

    def delete_project(self, project):
        deletion.retire(self.store, project)
        deadline = time.monotonic() + 2
        while deletion.pending(self.store, project):
            if not self.process:
                deletion.clean(self.store)
                return not deletion.pending(self.store, project)
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)
        return True

    def start_run(self, project, run, ids, config, *, hashes=None, legacy=False):
        number = self.store.enqueue(
            project, run, ids, config, self.capacity, hashes=hashes, legacy=legacy
        )
        return number

    def submit(
        self,
        project: str,
        run: str,
        ids: list[str],
        files: list[BinaryIO],
        config: RunConfig,
        *,
        recover=False,
    ):
        """Совместимость с multipart 0.5. Новому клиенту достаточно списка ID."""
        check_id(project)
        check_id(run)
        check_selection(ids)
        if len(ids) != len(files):
            raise invalid_set()
        with TemporaryDirectory(dir=self.root.parent) as temporary:
            sources = []
            hashes = []
            seen = {}
            for i, stream in enumerate(files):
                path = Path(temporary) / f"{i}.jpg"
                try:
                    digest = copy_original(stream, path)
                    read_jpeg(path).close()
                except PipelineError as exc:
                    error = exc.error
                    raise JobError(
                        422, error["code"], error["message"], error["action"]
                    ) from exc
                matches = seen.setdefault(digest, [])
                if any(same_bytes(path, other) for other in matches):
                    raise JobError(
                        422,
                        "duplicate_input",
                        "Снимки повторяются.",
                        "Добавьте другие ракурсы.",
                    )
                matches.append(path)
                sources.append(path)
                hashes.append(digest)
            folder = self.root / run
            if not recover and (folder / "request.json").is_file():
                old = read_json(folder / "request.json")
                if (
                    old["projectId"] != project
                    or RunConfig(**old["config"]) != config
                    or old["hashes"] != dict(zip(ids, hashes, strict=True))
                ):
                    raise conflict()
                if deletion.deleted(self.store, project):
                    raise missing_run()
                return
            projects = self.store.projects
            with projects.transaction(write=False) as db:
                if db.execute(
                    "SELECT 1 FROM deleted_runs WHERE client_id=?", (run,)
                ).fetchone():
                    raise conflict()
                existing = db.execute(
                    "SELECT 1 FROM runs WHERE client_id=? COLLATE NOCASE", (run,)
                ).fetchone()
                owner = db.execute(
                    "SELECT id FROM projects WHERE client_id=?", (project,)
                ).fetchone()
                empty = (
                    not owner
                    or not db.execute(
                        "SELECT 1 FROM photos WHERE project_id=?", (owner[0],)
                    ).fetchone()
                )
            if not existing and empty:
                if not owner:
                    projects.create(project, project)
                for key, path in zip(ids, sources, strict=True):
                    with path.open("rb") as stream:
                        projects.add(project, key, stream)
            return self.start_run(project, run, ids, config, hashes=hashes, legacy=True)

    def status(self, run, project=None, *, external=False):
        check_id(run)
        if external and project is None:
            raise missing_run()
        old = self.root / run / "status.json"
        if old.is_file():
            data = read_json(old)
            if (
                deletion.deleted(self.store, data["projectId"])
                or data["runId"] != run
                or project is not None
                and project != data["projectId"]
            ):
                raise missing_run()
            if data["status"] != "QUEUED":
                return data
        return self.store.status(run, project, external=external)

    def model_path(self, state):
        if "runNumber" not in state:
            return self.root / state["runId"] / "model.glb"
        return self.store.model_path(state["runId"], state["projectId"])

    def _recover_legacy(self):
        # Старые завершённые каталоги доступны без переноса и перезаписи.
        for path in self.root.glob("*/status.json"):
            state = read_json(path)
            if deletion.deleted(self.store, state["projectId"]):
                continue
            if state["status"] in ("READY", "ERROR"):
                continue
            folder = path.parent
            run = state["runId"]
            if state["status"] == "QUEUED":
                try:
                    self.store.status(run)
                    continue
                except JobError:
                    pass
                try:
                    manifest = read_json(folder / "request.json")
                    with ExitStack() as stack:
                        files = [
                            stack.enter_context(
                                (folder / "inputs" / f"{i}.jpg").open("rb")
                            )
                            for i in range(len(state["photoIds"]))
                        ]
                        self.submit(
                            state["projectId"],
                            run,
                            state["photoIds"],
                            files,
                            RunConfig(**manifest["config"]),
                            recover=True,
                        )
                    continue
                except (JobError, OSError, ValueError, KeyError):
                    logger.exception("Не удалось перенести прежнее задание %s", run)
            state.update(status="ERROR", error=interrupted())
            state["unusedPhotos"] = [
                {"photoId": key, "reason": state["error"]["message"]}
                for key in state["photoIds"]
            ]
            save_json(path, state)
