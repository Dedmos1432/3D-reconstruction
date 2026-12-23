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
        photo_id = f"p{index:06d}"
        try:
            image = prepare(photo, photo_id, root, config)
        except PipelineError as exc:
            exc.error["details"]["photo_id"] = photo_id
            raise
        except OSError as exc:
            raise PipelineError(
                "storage_error",
                f"Не удалось сохранить рабочие файлы кадра № {index}.",
                "Проверьте свободное место и права на запись.",
                photo_id=photo_id,
            ) from exc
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
            "pixel_center": [0.5, 0.5],
            "point_index_base": 0,
            "descriptor_bytes": 128,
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
    return process_run(root, photos, config.first_pass(), full=full)


def process_run(
    root: Path,
    photos: Iterable[PhotoInput],
    config: RunConfig,
    *,
    full: bool,
    managed: bool = False,
) -> dict:
    """Повторяется только M4, только один раз и до входа в SfM."""
    work = Workspace(root, managed)
    result = _process_pass(work, photos, config, full)
    if not (
        work.pass_no == 1
        and result.get("stage") == "matching"
        and result.get("error", {}).get("code") == "insufficient_connectivity"
        and result.get("stats", {}).get("max_original_side", 0) > 1600
    ):
        return result

    if managed:
        work.store.begin_second_pass(work.run)
        sources, retry = work.store.inputs(work.run)
        next_root = work.store.folder(work.run, 2)
    else:
        # Потоки multipart уже прочитаны. Берём неизменённые JPEG первого прохода.
        sources = [
            PhotoInput(
                im["name"], root / "originals" / f"{im['id']}.jpg", im["photo_id"]
            )
            for im in result["images"]
        ]
        retry = config.second_pass()
        next_root = root / "pass-2"

    try:
        next_root.mkdir()
        final = _process_pass(Workspace(next_root, managed), sources, retry, full)
        if not managed:
            # CLI и синхронный API разрешают пути относительно корня запуска.
            save_json(root / "result-pass-1.json", result)
            for field in ("model", "sfm", "dense", "mesh", "sparse", "cloud"):
                if field in final:
                    final[field] = "pass-2/" + final[field]
            final["img"] = "pass-2/img.json"
            save_json(root / "result.json", final)
        return final
    except OSError:
        return dict(
            failure(
                work.run,
                "preparation",
                PipelineError(
                    "storage_error",
                    "Не удалось сохранить данные второго прохода.",
                    "Проверьте свободное место и права на запись.",
                ),
            ),
            passNumber=2,
        )


def _process_pass(work: Workspace, photos, config: RunConfig, full: bool) -> dict:
    root = work.root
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
        if work.store:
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
        if process.returncode == 74:
            raise OSError("Не удалось записать отчёт вычислений.")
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
