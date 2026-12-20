import asyncio
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from .api.projects import router as projects_router
from .api.reconstructions import router as jobs_router
from .api.sfm import router as sfm_router
from .jobs import JobError, JobQueue


@asynccontextmanager
async def lifespan(application: FastAPI):
    jobs = await asyncio.to_thread(JobQueue, application.state.work_dir)
    application.state.jobs = jobs
    application.state.projects = jobs.store.projects
    await asyncio.to_thread(jobs.start)
    try:
        yield
    finally:
        await asyncio.to_thread(jobs.close)


app = FastAPI(lifespan=lifespan, title="3D-реконструкция помещений", openapi_url=None)
app.state.work_dir = Path(__file__).resolve().parents[1] / "work"
app.include_router(sfm_router)
app.include_router(jobs_router)
app.include_router(projects_router)


@app.exception_handler(sqlite3.Error)
@app.exception_handler(OSError)
async def storage_error(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={
            "status": "ERROR",
            "error": {
                "code": "storage_error",
                "message": "Хранилище сервера недоступно.",
                "action": "Проверьте свободное место и повторите запрос.",
            },
        },
    )


@app.exception_handler(JobError)
async def job_error(request: Request, exc: JobError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status, content={"status": "ERROR", "error": exc.error}
    )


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
                "action": "Проверьте идентификаторы, файлы photos и настройки JSON в поле config.",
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
