"""M2. Один ответ на каждый переданный файл в порядке multipart."""

import sqlite3
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, File, Form, Request, UploadFile

from ..errors import JobError
from ..reconstruction.models import PipelineError

router = APIRouter(prefix="/api/projects")


def storage_error():
    return JobError(
        500,
        "storage_error",
        "Не удалось сохранить данные проекта.",
        "Проверьте свободное место на сервере и повторите попытку.",
    )


@router.delete("/{project_id}")
def delete(request: Request, project_id: str):
    complete = request.app.state.jobs.delete_project(project_id)
    return {"projectId": project_id, "cleanupPending": not complete}


@router.put("/{project_id}")
def create(request: Request, project_id: str, name: Annotated[str, Form()]):
    try:
        return request.app.state.projects.create(project_id, name)
    except (OSError, sqlite3.Error) as exc:
        raise storage_error() from exc


@router.post("/{project_id}/photos")
def add_photos(
    request: Request,
    project_id: str,
    photos: Annotated[list[UploadFile], File()],
    photo_ids: Annotated[list[str] | None, Form(alias="photoIds")] = None,
):
    if photo_ids is not None and len(photo_ids) != len(photos):
        raise JobError(
            422,
            "invalid_set",
            "Число файлов и номеров различается.",
            "Укажите номер для каждого снимка.",
        )
    results = []
    for index, upload in enumerate(photos):
        key = photo_ids[index] if photo_ids is not None else str(uuid4())
        try:
            result = request.app.state.projects.add(project_id, key, upload.file)
        except (PipelineError, JobError, OSError, sqlite3.Error) as exc:
            error = (
                exc.error
                if isinstance(exc, (PipelineError, JobError))
                else storage_error().error
            )
            result = {
                "result": error["code"],
                "message": error["message"] + " " + error["action"],
            }
        results.append({"index": index + 1, **result})
    return {"projectId": project_id, "results": results}


@router.put("/{project_id}/photos/{photo_id}")
def set_included(request: Request, project_id: str, photo_id: str, included: bool):
    try:
        return request.app.state.projects.include(project_id, photo_id, included)
    except (OSError, sqlite3.Error) as exc:
        raise storage_error() from exc
