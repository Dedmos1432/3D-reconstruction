from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

app = FastAPI(title="3D-реконструкция помещений", openapi_url=None)


@app.get("/health")
async def health() -> dict[str, Literal["ok"]]:
    """Проверяет доступность HTTP-сервера без запуска вычислений."""
    return {"status": "ok"}


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
    messages = {
        404: "Ресурс не найден.",
        405: "Метод запроса не поддерживается.",
    }
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": messages.get(exc.status_code, "Не удалось выполнить запрос.")},
        headers=exc.headers,
    )
