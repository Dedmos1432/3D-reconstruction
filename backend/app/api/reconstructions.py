from typing import Annotated

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import ValidationError

from ..jobs import JobError
from ..reconstruction.models import RunConfig

router = APIRouter(prefix="/api/reconstructions")


@router.post("", status_code=202)
def submit(
    request: Request,
    project_id: Annotated[str, Form(alias="projectId")],
    run_id: Annotated[str, Form(alias="runId")],
    photo_ids: Annotated[list[str], Form(alias="photoIds")],
    photos: Annotated[list[UploadFile], File()],
    config: Annotated[str, Form()] = "{}",
):
    try:
        options = RunConfig.model_validate_json(config)
    except ValidationError as exc:
        raise JobError(
            422,
            "invalid_config",
            "Неверные параметры обработки.",
            "Проверьте настройки запуска.",
        ) from exc
    try:
        request.app.state.jobs.submit(
            project_id, run_id, photo_ids, [photo.file for photo in photos], options
        )
    except OSError as exc:
        raise JobError(
            500,
            "storage_error",
            "Сервер не смог сохранить снимки.",
            "Проверьте доступное место и повторите запрос.",
        ) from exc
    return {"runId": run_id}


@router.get("/{run_id}")
def status(request: Request, run_id: str):
    return request.app.state.jobs.status(run_id)


@router.get("/{run_id}/model")
def model(request: Request, run_id: str):
    jobs = request.app.state.jobs
    state = jobs.status(run_id)
    if state["status"] != "READY":
        raise JobError(
            409,
            "not_ready",
            "Готовой модели для этого запуска нет.",
            "Проверьте состояние реконструкции.",
        )
    path = jobs.root / run_id / "model.glb"
    if not path.is_file():
        raise JobError(
            500,
            "missing_model",
            "Сервер не нашёл файл модели.",
            "Проверьте хранилище сервера и повторите построение.",
        )
    return FileResponse(
        path,
        media_type="model/gltf-binary",
        filename="model.glb",
        headers={"X-Run-Id": run_id, "X-Model-Scale": "relative"},
    )
