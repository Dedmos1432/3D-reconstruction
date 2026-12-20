"""M4 → SfM → OpenMVS → GLB. Каждый запуск владеет одной новой рабочей директорией."""

import json
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path
from threading import Lock
from uuid import uuid4

from ..jpeg import MAX_PHOTOS, same_bytes
from .models import PhotoInput, PipelineError, RunConfig
from .preprocessing import prepare
from .workspace import Workspace, save_json

DEFAULT_CONFIG = RunConfig()
# Общий лимит нативных вычислений для очереди и прежних диагностических маршрутов.
COMPUTE_SLOT = Lock()


def failure(run_id: str, stage: str, error: PipelineError) -> dict:
    return {"runId": run_id, "status": "error", "stage": stage, "error": error.error}


def _prepare_inputs(photos: Iterable[PhotoInput], work: Workspace, config: RunConfig):
    root = work.root
    for folder in ("originals", "images", "thumbnails"):
        (root / folder).mkdir()
    images = []
    hashes = {}
    for index, photo in enumerate(photos, start=1):
        if index > MAX_PHOTOS:
            raise PipelineError(
                "too_many_images",
                "В серии больше 80 снимков.",
                "Исключите лишние фотографии.",
            )
        image = prepare(photo, f"p{index:06d}", root, config)
        matches = hashes.setdefault(image["sha256"], [])
        for previous in matches:
            if not same_bytes(root / image["original"], root / previous["original"]):
                continue
            raise PipelineError(
                "duplicate_input",
                "В наборе повторяется снимок.",
                "Оставьте одну копию и добавьте другой ракурс.",
                photos=[previous["name"], image["name"]],
            )
        matches.append(image)
        images.append(image)
    if len(images) < 3:
        raise PipelineError(
            "too_few_images",
            "Для реконструкции нужны три разных снимка.",
            "Добавьте недостающие ракурсы.",
            missing=3 - len(images),
        )
    save_json(
        root / "img.json",
        {
            "runId": work.run,
            "passNumber": work.pass_no,
            "config": config.model_dump(),
            "images": images,
            "database": "database.db",
            "pairs": [],
            "camera_model": "SIMPLE_RADIAL",
            "features": "SIFT",
            "matching": "L2",
            "verification": "F_USAC_DEFAULT",
        },
    )


def run_sfm(
    photos: Iterable[PhotoInput], work_dir: Path, config: RunConfig = DEFAULT_CONFIG
) -> dict:
    return _run(photos, work_dir, config, full=False)


def run_reconstruction(
    photos: Iterable[PhotoInput], work_dir: Path, config: RunConfig = DEFAULT_CONFIG
) -> dict:
    return _run(photos, work_dir, config, full=True)


def current_stage(root: Path, fallback: str) -> str:
    try:
        return (root / "stage.txt").read_text(encoding="ascii").strip() or fallback
    except OSError:
        return fallback


def _run(photos, work_dir: Path, config: RunConfig, *, full: bool) -> dict:
    run_id = uuid4().hex
    root = work_dir.absolute() / run_id
    stage = "preparation"
    try:
        root.mkdir(parents=True)
    except OSError:
        return failure(
            run_id,
            stage,
            PipelineError(
                "storage_error",
                "Не удалось создать папку запуска.",
                "Проверьте свободное место и права на запись.",
            ),
        )
    return process_run(root, photos, config, full=full)


def process_run(
    root: Path,
    photos: Iterable[PhotoInput],
    config: RunConfig,
    *,
    full: bool,
    managed: bool = False,
) -> dict:
    """Запуск в уже выделенной папке. У очереди каждый проход хранится отдельно."""
    work = Workspace(root, managed)
    run_id = work.run
    stage = "preparation"
    try:
        save_json(root / "config.json", config.model_dump())
        _prepare_inputs(photos, work, config)
        stage = "matching"
        work.stage(stage)
        # Изолируем нативные библиотеки и их глобальные настройки журналов.
        # В команду попадает только путь, построенный сервером.
        command = [sys.executable, "-m", "app.reconstruction.worker", str(root)]
        if managed:
            command.append("--managed")
        if full:
            command.append("--full")
        with COMPUTE_SLOT, (root / "diagnostics.log").open("wb") as log:
            process = subprocess.run(
                command,
                cwd=Path(__file__).resolve().parents[2],
                stdout=log,
                stderr=subprocess.STDOUT,
                check=False,
            )
        if process.returncode != 0:
            stage = current_stage(root, stage)
            raise PipelineError(
                "worker_failed",
                "Вычислительный процесс прервался.",
                "Проверьте установку зависимостей и доступную память.",
            )
        return json.loads((root / "result.json").read_text(encoding="utf-8"))
    except PipelineError as exc:
        result = failure(run_id, stage, exc)
    except (OSError, ValueError):
        result = failure(
            run_id,
            current_stage(root, stage),
            PipelineError(
                "storage_error",
                "Не удалось сохранить или прочитать данные запуска.",
                "Проверьте доступ к файлам и свободное место.",
            ),
        )
    result["passNumber"] = work.pass_no
    try:
        save_json(root / "result.json", result)
    except OSError:
        pass  # При заполненном диске ошибка всё равно возвращается клиенту.
    return result
