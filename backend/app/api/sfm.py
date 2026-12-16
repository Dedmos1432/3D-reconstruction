from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from ..reconstruction.models import PhotoInput, RunConfig
from ..reconstruction.pipeline import run_sfm

router = APIRouter()


@router.post("/sfm")
def sfm(
    request: Request,
    photos: list[UploadFile] | None = File(None),
    config: str = Form("{}"),
) -> JSONResponse:
    """Синхронный обработчик FastAPI выполняет работу в пуле потоков."""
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
    result = run_sfm(sources, Path(request.app.state.work_dir), options)
    status = 200
    if result["status"] == "error":
        internal = {
            "worker_failed",
            "storage_error",
            "computation_failed",
            "copy_failed",
        }
        status = 500 if result["error"]["code"] in internal else 422
    return JSONResponse(content=result, status_code=status)
