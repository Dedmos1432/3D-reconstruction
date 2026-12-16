from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import ValidationError

from ..reconstruction.models import PhotoInput, RunConfig
from ..reconstruction.pipeline import run_reconstruction, run_sfm

router = APIRouter()


@router.post("/sfm")
def sfm(
    request: Request,
    photos: Annotated[list[UploadFile] | None, File()] = None,
    config: Annotated[str, Form()] = "{}",
) -> Response:
    return _process(request, photos, config, full=False)


@router.post("/reconstruct")
def reconstruct(
    request: Request,
    photos: Annotated[list[UploadFile] | None, File()] = None,
    config: Annotated[str, Form()] = "{}",
) -> Response:
    return _process(request, photos, config, full=True)


def _process(request, photos, config, *, full: bool) -> Response:
    """Оба синхронных обработчика FastAPI работают в пуле потоков."""
    try:
        options = RunConfig.model_validate_json(config)
    except ValidationError:
        return JSONResponse(
            status_code=422,
            content={
                "status": "error",
                "error": {
                    "code": "invalid_config",
                    "message": "Неверные параметры обработки.",
                    "action": "Проверьте значения и имена полей JSON.",
                },
            },
        )
    sources = [
        PhotoInput(upload.filename or f"photo-{i}", upload.file)
        for i, upload in enumerate(photos or [], start=1)
    ]
    work = Path(request.app.state.work_dir)
    run = run_reconstruction if full else run_sfm
    result = run(sources, work, options)
    if full and result["status"] == "success":
        return FileResponse(
            work / result["runId"] / result["model"],
            media_type="model/gltf-binary",
            filename="model.glb",
            headers={"X-Run-Id": result["runId"], "X-Model-Scale": result["scale"]},
        )
    status = 200
    if result["status"] == "error":
        internal = {
            "worker_failed",
            "storage_error",
            "computation_failed",
            "copy_failed",
            "openmvs_missing",
            "openmvs_unavailable",
            "undistortion_failed",
            "conversion_failed",
            "consistency_failed",
            "packaging_failed",
            "validation_failed",
            "invalid_glb",
        }
        status = 500 if result["error"]["code"] in internal else 422
    return JSONResponse(content=result, status_code=status)
