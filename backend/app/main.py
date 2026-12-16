from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from .api.sfm import router as sfm_router

app = FastAPI(title="3D-реконструкция помещений", openapi_url=None)
app.state.work_dir = Path(__file__).resolve().parents[1] / "work"
app.include_router(sfm_router)


@app.get("/health")
async def health() -> dict[str, Literal["ok"]]:
    """Проверяет доступность HTTP-сервера без запуска вычислений."""
    return {"status": "ok"}


@app.exception_handler(RequestValidationError)
async def invalid_request(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={
            "status": "error",
            "error": {
                "code": "invalid_request",
                "message": "Неверный формат входных данных.",
                "action": "Передайте JPEG в полях photos и настройки JSON в поле config.",
            },
        },
    )


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
    messages = {
        404: "Ресурс не найден.",
        405: "Метод запроса не поддерживается.",
    }
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "detail": messages.get(exc.status_code, "Не удалось выполнить запрос.")
        },
        headers=exc.headers,
    )
