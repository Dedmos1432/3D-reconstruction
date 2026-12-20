from typing import Annotated

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import ValidationError

from ..jobs import JobError
from ..reconstruction.models import RunConfig

router = APIRouter(prefix="/api")


@router.post("/projects/{project_id}/runs", status_code=202)
def create_run(
    request: Request,
    project_id: str,
    run_id: Annotated[str, Form(alias="runId")],
    photo_ids: Annotated[list[str], Form(alias="photoIds")],
    hashes: Annotated[list[str] | None, Form(alias="photoHashes")] = None,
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
    number = request.app.state.jobs.start_run(
        project_id, run_id, photo_ids, options, hashes=hashes
    )
    return {"projectId": project_id, "runId": run_id, "runNumber": number}


@router.get("/projects/{project_id}/runs")
def history(request: Request, project_id: str):
    return request.app.state.jobs.store.history(project_id)


@router.post("/reconstructions", status_code=202)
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


@router.get("/reconstructions/{run_id}")
def status(
    request: Request,
    run_id: str,
    project: Annotated[str | None, Query(alias="projectId")] = None,
):
    return request.app.state.jobs.status(run_id, project, external=True)


@router.get("/reconstructions/{run_id}/model")
def model(
    request: Request,
    run_id: str,
    project: Annotated[str | None, Query(alias="projectId")] = None,
):
    jobs = request.app.state.jobs
    state = jobs.status(run_id, project, external=True)
    if state["status"] != "READY":
        raise JobError(
            409,
            "not_ready",
            "Готовой модели для этого запуска нет.",
            "Проверьте состояние реконструкции.",
        )
    path = jobs.model_path(state)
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
