"""M8. Метаданные проекта и неизменяемые файлы исходных снимков."""

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO
from uuid import uuid4

from PIL import ImageOps

from .errors import JobError, check_id
from .jpeg import MAX_PHOTOS, copy_original, read_jpeg, same_bytes


def project_name(raw: str) -> str:
    name = raw.strip()
    if not 1 <= len(name) <= 100 or any(
        ord(c) < 32 or 127 <= ord(c) <= 159 or c in "\u2028\u2029" for c in raw
    ):
        raise JobError(
            422,
            "invalid_name",
            "Недопустимое название помещения.",
            "Введите от 1 до 100 символов без переносов строки и управляющих знаков.",
        )
    return name


def check_capacity(db, project: int):
    count = db.execute(
        "SELECT COUNT(*) FROM photos WHERE project_id=? AND included=1", (project,)
    ).fetchone()[0]
    if count >= MAX_PHOTOS:
        raise JobError(
            409,
            "full",
            "В наборе уже 80 снимков.",
            "Сначала исключите один из кадров.",
        )


class ProjectStore:
    def __init__(self, work: Path):
        self.root = work / "projects"
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "projects.sqlite3"
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS deleted_projects (client_id TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS deleted_runs (client_id TEXT PRIMARY KEY COLLATE NOCASE);
                CREATE TABLE IF NOT EXISTS cleanup (
                    project TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL,
                    PRIMARY KEY(project,kind,name)
                );
                CREATE TABLE IF NOT EXISTS projects (
                    id INTEGER PRIMARY KEY,
                    client_id TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS photos (
                    id INTEGER PRIMARY KEY,
                    project_id INTEGER NOT NULL REFERENCES projects(id),
                    client_id TEXT NOT NULL,
                    original TEXT NOT NULL UNIQUE,
                    thumbnail TEXT NOT NULL UNIQUE,
                    width INTEGER NOT NULL, height INTEGER NOT NULL,
                    orientation INTEGER NOT NULL CHECK(orientation BETWEEN 1 AND 8),
                    size INTEGER NOT NULL, sha256 TEXT NOT NULL,
                    included INTEGER NOT NULL DEFAULT 1 CHECK(included IN (0,1)),
                    UNIQUE(project_id, client_id)
                );
                CREATE INDEX IF NOT EXISTS by_hash ON photos(project_id, sha256);
                CREATE INDEX IF NOT EXISTS active ON photos(project_id, included);
            """)

    @contextmanager
    def transaction(self, *, write=True):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    @contextmanager
    def _write(self, key: str, name: str | None = None):
        check_id(key)
        with self.transaction() as db:
            # Проверка свободного места в серии и включение выполняются под одной блокировкой.
            if db.execute(
                "SELECT 1 FROM deleted_projects WHERE client_id=?", (key,)
            ).fetchone():
                raise JobError(
                    410, "deleted", "Проект удалён.", "Создайте новый проект."
                )
            if name is not None:
                db.execute(
                    "INSERT INTO projects(client_id,name) VALUES (?,?) "
                    "ON CONFLICT(client_id) DO NOTHING",
                    (key, name),
                )
            row = db.execute(
                "SELECT * FROM projects WHERE client_id=?", (key,)
            ).fetchone()
            if row is None:
                raise JobError(
                    404,
                    "missing_project",
                    "Проект не найден.",
                    "Откройте проект заново.",
                )
            if name is not None and row["name"] != name:
                raise JobError(
                    409,
                    "conflict",
                    "Проект уже существует с другим именем.",
                    "Проверьте проект.",
                )
            yield db, row["id"]

    def create(self, key: str, name: str):
        name = project_name(name)
        with self._write(key, name) as (db, project):
            active = db.execute(
                "SELECT client_id FROM photos WHERE project_id=? AND included=1 ORDER BY id",
                (project,),
            )
            return {
                "projectId": key,
                "id": project,
                "name": name,
                "includedIds": [row[0] for row in active],
            }

    def include(self, key: str, photo: str, included: bool):
        check_id(photo)
        with self._write(key) as (db, project):
            row = db.execute(
                "SELECT * FROM photos WHERE project_id=? AND client_id=?",
                (project, photo),
            ).fetchone()
            if row is None:
                raise JobError(
                    404,
                    "missing_photo",
                    "Снимок не найден в проекте.",
                    "Добавьте его снова.",
                )
            if included and not row["included"]:
                check_capacity(db, project)
            db.execute("UPDATE photos SET included=? WHERE id=?", (included, row["id"]))
            return {"photoId": photo, "included": included}

    def add(self, key: str, photo: str, stream: BinaryIO):
        check_id(key)
        check_id(photo)
        with TemporaryDirectory(dir=self.root) as folder:
            source = Path(folder) / "original.jpg"
            digest = copy_original(stream, source)
            preview = Path(folder) / "thumb.jpg"
            with read_jpeg(source) as image:
                width, height = image.size
                orientation = image.getexif().get(274, 1)
                with ImageOps.exif_transpose(image) as oriented:
                    oriented.thumbnail((384, 384))
                    oriented.convert("RGB").save(preview, quality=88)

            # Ключи не зависят от имени файла или идентификаторов клиента.
            token = uuid4().hex
            original = self.root / f"{token}.jpg"
            thumbnail = self.root / f"{token}-thumb.jpg"
            created = []
            try:
                with self._write(key) as (db, project):
                    rows = db.execute(
                        "SELECT * FROM photos WHERE project_id=? AND sha256=?",
                        (project, digest),
                    )
                    for row in rows:
                        if not same_bytes(source, self.root / row["original"]):
                            continue
                        if row["included"]:
                            return {
                                "photoId": row["client_id"],
                                "result": "duplicate",
                                "message": "Снимок уже включён. Выберите другой ракурс.",
                            }
                        check_capacity(db, project)
                        db.execute(
                            "UPDATE photos SET included=1 WHERE id=?", (row["id"],)
                        )
                        return {"photoId": row["client_id"], "result": "restored"}
                    check_capacity(db, project)
                    if db.execute(
                        "SELECT 1 FROM photos WHERE project_id=? AND client_id=?",
                        (project, photo),
                    ).fetchone():
                        raise JobError(
                            409,
                            "conflict",
                            "Этот номер уже занят.",
                            "Добавьте файл заново.",
                        )
                    for current, final in ((source, original), (preview, thumbnail)):
                        # Публикуем только полностью записанные файлы без перезаписи существующих.
                        final.hardlink_to(current)
                        created.append(final)
                    db.execute(
                        "INSERT INTO photos(project_id,client_id,original,thumbnail,width,"
                        "height,orientation,size,sha256) VALUES (?,?,?,?,?,?,?,?,?)",
                        (
                            project,
                            photo,
                            original.name,
                            thumbnail.name,
                            width,
                            height,
                            orientation,
                            source.stat().st_size,
                            digest,
                        ),
                    )
            except Exception:
                # При неоднозначном исходе COMMIT оставляем зарегистрированные файлы.
                if created:
                    with closing(sqlite3.connect(self.path)) as db:
                        if not db.execute(
                            "SELECT 1 FROM photos WHERE original=? OR thumbnail=?",
                            (original.name, thumbnail.name),
                        ).fetchone():
                            for path in created:
                                path.unlink(missing_ok=True)
                raise
            return {"photoId": photo, "result": "added"}
