"""Удаление метаданных и устойчивый список объектов для единственного worker."""

import json
import logging
import re
import shutil

from .errors import JobError, check_id

logger = logging.getLogger(__name__)


def deleted(store, project):
    with store.projects.transaction(write=False) as db:
        return bool(
            db.execute(
                "SELECT 1 FROM deleted_projects WHERE client_id=?", (project,)
            ).fetchone()
        )


def retire(store, project):
    check_id(project)
    # В 0.5 завершённые запуски могли остаться только на диске.
    legacy = set()
    for path in store.root.glob("*/status.json"):
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            if state["projectId"] == project and state["runId"] == path.parent.name:
                check_id(state["runId"])
                legacy.add(state["runId"])
        except (FileNotFoundError, ValueError, KeyError, TypeError, JobError):
            continue
    with store.projects.transaction() as db:
        db.execute("INSERT OR IGNORE INTO deleted_projects VALUES (?)", (project,))
        owner = db.execute(
            "SELECT id FROM projects WHERE client_id=?", (project,)
        ).fetchone()
        runs = set()
        if owner:
            runs.update(
                row[0]
                for row in db.execute(
                    "SELECT client_id FROM runs WHERE project_id=?", (owner[0],)
                )
            )
            for photo in db.execute(
                "SELECT original,thumbnail FROM photos WHERE project_id=?", (owner[0],)
            ):
                db.executemany(
                    "INSERT INTO cleanup VALUES (?,'photo',?)",
                    [(project, name) for name in photo],
                )
            # Триггеры запрещают удалять состав и модель существующего запуска.
            # Проверка всех внешних ключей остаётся обязательной на COMMIT.
            db.execute("PRAGMA defer_foreign_keys=ON")
            ids = db.execute(
                "SELECT id FROM runs WHERE project_id=?", (owner[0],)
            ).fetchall()
            db.execute("DELETE FROM runs WHERE project_id=?", (owner[0],))
            db.executemany("DELETE FROM models WHERE run_id=?", ids)
            db.execute("DELETE FROM run_photos WHERE project_id=?", (owner[0],))
            db.execute("DELETE FROM photos WHERE project_id=?", (owner[0],))
            db.execute("DELETE FROM projects WHERE id=?", (owner[0],))
        for run in runs | legacy:
            if db.execute(
                "SELECT 1 FROM runs WHERE client_id=? COLLATE NOCASE", (run,)
            ).fetchone():
                continue
            db.execute("INSERT OR IGNORE INTO deleted_runs VALUES (?)", (run,))
            db.execute(
                "INSERT OR IGNORE INTO cleanup VALUES (?,'run',?)", (project, run)
            )


def pending(store, project):
    with store.projects.transaction(write=False) as db:
        return bool(
            db.execute("SELECT 1 FROM cleanup WHERE project=?", (project,)).fetchone()
        )


def clean(store, active=None):
    with store.projects.transaction(write=False) as db:
        rows = db.execute(
            "SELECT * FROM cleanup WHERE project IS NOT ?", (active,)
        ).fetchall()
    done = []
    for project, kind, name in rows:
        try:
            if kind == "run":
                check_id(name)
                path = store.root / name
                if path.is_symlink() or path.is_junction():
                    raise OSError("Ссылка вместо каталога запуска")
                try:
                    shutil.rmtree(path)
                except FileNotFoundError:
                    pass
            elif kind == "photo" and re.fullmatch(r"[0-9a-f]{32}(-thumb)?[.]jpg", name):
                (store.projects.root / name).unlink(missing_ok=True)
            else:
                raise OSError("Неверный ключ файла")
        except (OSError, JobError):
            logger.warning("Не завершена очистка проекта %s, объект %s", project, name)
            continue
        done.append((project, kind, name))
    if done:
        with store.projects.transaction() as db:
            db.executemany(
                "DELETE FROM cleanup WHERE project=? AND kind=? AND name=?", done
            )
