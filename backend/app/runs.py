"""M8. Транзакции над составом, очередью, итогами участия и моделями."""

import hashlib
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryFile

from .errors import (
    JobError,
    check_id,
    conflict,
    invalid_set,
    missing_run,
    wrong_selection,
)
from .jpeg import MAX_PHOTOS, same_bytes
from .projects import ProjectStore
from .reconstruction.models import PhotoInput, RunConfig, mesh_decision


def encode(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False)


def parameters(config: RunConfig):
    return encode([config.first_pass().model_dump(), config.second_pass().model_dump()])


def check_selection(ids):
    if not 3 <= len(ids) <= MAX_PHOTOS or len(set(ids)) != len(ids):
        raise invalid_set()
    for key in ids:
        check_id(key)


def _frames(db, number):
    return db.execute(
        """SELECT p.*, s.used, s.reason FROM run_photos s JOIN photos p
           ON p.id=s.photo_id AND p.project_id=s.project_id
           WHERE s.run_id=? ORDER BY s.position""",
        (number,),
    ).fetchall()


def _run(db, key, project=None):
    row = db.execute(
        """SELECT r.*, p.client_id AS owner FROM runs r JOIN projects p
           ON p.id=r.project_id WHERE r.client_id=?""",
        (key,),
    ).fetchone()
    if not row or (project is not None and project != row["owner"]):
        raise missing_run()
    return row


class RunStore:
    def __init__(self, work: Path, *, initialize=True):
        self.work = work.resolve()
        self.root = self.work / "jobs"
        self.projects = ProjectStore(self.work)
        if initialize:
            self.root.mkdir(exist_ok=True)
            with closing(sqlite3.connect(self.projects.path, timeout=15)) as db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version > 2:
                    raise RuntimeError(
                        "База проектов создана более новой версией сервера."
                    )
                for script in ("runs.sql", "runs_v2.sql")[version:]:
                    db.executescript(
                        Path(__file__).with_name(script).read_text(encoding="utf8")
                    )

    def folder(self, run: str, pass_no: int = 1):
        check_id(run)
        return self.root / run / f"pass-{pass_no}"

    def enqueue(
        self,
        project: str,
        run: str,
        ids: list[str],
        config: RunConfig,
        capacity: int,
        *,
        hashes=None,
        legacy=False,
    ):
        check_id(project)
        check_id(run)
        check_selection(ids)
        params = parameters(config)
        if hashes is not None and len(hashes) != len(ids):
            raise invalid_set()
        expected = dict(zip(ids, hashes, strict=True)) if hashes is not None else None
        with self.projects.transaction() as db:
            if db.execute(
                "SELECT 1 FROM deleted_runs WHERE client_id=?", (run,)
            ).fetchone():
                raise conflict()
            if db.execute(
                "SELECT 1 FROM runs WHERE client_id=? COLLATE NOCASE AND client_id!=?",
                (run, run),
            ).fetchone():
                raise conflict()
            old = db.execute("SELECT * FROM runs WHERE client_id=?", (run,)).fetchone()
            if old:
                frames = _frames(db, old["id"])
                # В 0.6 запрос без max_features фиксировал 4096. Не подменяем
                # его сохранённые параметры новым значением по умолчанию.
                same_config = old["parameters"] == params
                if not same_config and "max_features" not in config.model_fields_set:
                    previous = config.model_copy(update={"max_features": 4096})
                    same_config = old["parameters"] == parameters(previous)
                # Повтор проверяем относительно S(r), даже если A(p) уже изменён.
                if (
                    not db.execute(
                        "SELECT 1 FROM projects WHERE id=? AND client_id=?",
                        (old["project_id"], project),
                    ).fetchone()
                    or not same_config
                    or set(ids) != {p["client_id"] for p in frames}
                    or expected is not None
                    and expected != {p["client_id"]: p["sha256"] for p in frames}
                ):
                    raise conflict()
                return old["id"]
            owner = db.execute(
                "SELECT id FROM projects WHERE client_id=?", (project,)
            ).fetchone()
            if not owner:
                raise JobError(
                    404,
                    "missing_project",
                    "Проект не найден.",
                    "Сначала передайте снимки.",
                )
            owner = owner[0]
            rows = db.execute(
                "SELECT * FROM photos WHERE project_id=? AND included=1 ORDER BY id",
                (owner,),
            ).fetchall()
            photos = {p["client_id"]: p for p in rows}
            if (
                photos.keys() != set(ids)
                or expected is not None
                and any(expected[k] != p["sha256"] for k, p in photos.items())
            ):
                raise wrong_selection()
            seen = {}
            for p in rows:
                source = self.projects.root / p["original"]
                if not source.is_file() or source.stat().st_size != p["size"]:
                    raise JobError(
                        409,
                        "missing_photo",
                        "Оригинал недоступен.",
                        "Восстановите файл снимка.",
                    )
                matches = seen.setdefault(p["sha256"], [])
                if any(same_bytes(source, other) for other in matches):
                    raise invalid_set()
                matches.append(source)
            if (
                db.execute(
                    "SELECT count(*) FROM runs WHERE status='QUEUED'"
                ).fetchone()[0]
                >= capacity
            ):
                raise JobError(
                    429,
                    "queue_full",
                    "Очередь вычислений заполнена.",
                    "Повторите запрос позже.",
                )
            if (self.root / run).exists() and not (
                legacy and (self.root / run / "status.json").is_file()
            ):
                raise conflict()
            number = db.execute(
                """INSERT INTO runs(client_id,project_id,created_at,status,parameters,frame_count,legacy)
                   VALUES (?,?,?,'QUEUED',?,?,?)""",
                (run, owner, time.time_ns(), params, len(ids), legacy),
            ).lastrowid
            db.executemany(
                "INSERT INTO run_photos(run_id,project_id,photo_id,position) VALUES (?,?,?,?)",
                ((number, owner, photos[k]["id"], i) for i, k in enumerate(ids)),
            )
            # В очередь попадает исключительно зафиксированная строка. Рабочие файлы
            # создаёт обработчик после COMMIT. Проверка записи не занимает каталог запуска.
            with TemporaryFile(dir=self.root) as probe:
                probe.write(b"1")
                probe.flush()
            return number

    def count(self, *, queued_only=False):
        condition = (
            "status='QUEUED'" if queued_only else "status IN ('QUEUED','PROCESSING')"
        )
        with self.projects.transaction(write=False) as db:
            return db.execute(
                "SELECT count(*) FROM runs WHERE " + condition
            ).fetchone()[0]

    def claim(self):
        with self.projects.transaction() as db:
            job = db.execute(
                "SELECT * FROM runs WHERE status='QUEUED' ORDER BY id LIMIT 1"
            ).fetchone()
            if not job:
                return None
            db.execute(
                "UPDATE runs SET status='PROCESSING', stage='PREPARATION' WHERE id=?",
                (job["id"],),
            )
            return job["client_id"]

    def inputs(self, run):
        with self.projects.transaction(write=False) as db:
            row = _run(db, run)
            if row["status"] != "PROCESSING":
                raise conflict()
            frames = _frames(db, row["id"])
            config = RunConfig(**json.loads(row["parameters"])[row["pass_no"] - 1])
        photos = []
        for index, p in enumerate(frames, 1):
            path = self.projects.root / p["original"]
            try:
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
            except OSError as exc:
                raise JobError(
                    409,
                    "missing_photo",
                    f"Не удалось прочитать оригинал кадра № {index}.",
                    "Проверьте доступ к файлу и восстановите снимок.",
                    photoId=p["client_id"],
                    passNumber=row["pass_no"],
                ) from exc
            if digest != p["sha256"]:
                raise JobError(
                    409,
                    "damaged_photo",
                    f"Изменился оригинал кадра № {index}.",
                    "Восстановите исходный снимок.",
                    photoId=p["client_id"],
                    passNumber=row["pass_no"],
                )
            photos.append(PhotoInput(p["client_id"] + ".jpg", path, p["client_id"]))
        return photos, config

    def matches_inputs(self, run, pass_no, images, config):
        """Сверка опубликованного IMG именно с S(r), а не текущей подборкой."""
        with self.projects.transaction(write=False) as db:
            row = _run(db, run)
            return (
                row["status"] == "PROCESSING"
                and row["pass_no"] == pass_no
                and json.loads(row["parameters"])[pass_no - 1] == config
                and [(im["photo_id"], im["sha256"]) for im in images]
                == [(p["client_id"], p["sha256"]) for p in _frames(db, row["id"])]
            )

    def begin_second_pass(self, run):
        with self.projects.transaction() as db:
            row = _run(db, run)
            first = self.folder(run, 1) / "img.json"
            if (
                row["status"] != "PROCESSING"
                or row["stage"] != "MATCHING"
                or row["pass_no"] != 1
                or row["img_key"] != first.relative_to(self.work).as_posix()
                or not first.is_file()
                or not any(
                    max(p["width"], p["height"]) > 1600 for p in _frames(db, row["id"])
                )
            ):
                raise conflict()
            db.execute(
                """UPDATE runs SET pass_no=2,stage='PREPARATION',first_img_key=img_key,
                   img_key=NULL WHERE id=?""",
                (row["id"],),
            )

    def checkpoint(self, run, pass_no, stage, artifact=None):
        folder = self.folder(run, pass_no)
        key = None
        if artifact:
            file = folder / {"img": "img.json", "geo": "geo.json"}[artifact]
            if not file.is_file():
                raise FileNotFoundError(file)
            key = file.relative_to(self.work).as_posix()
        with self.projects.transaction() as db:
            row = _run(db, run)
            if row["status"] != "PROCESSING" or row["pass_no"] != pass_no:
                raise conflict()
            if artifact == "geo" and not row["img_key"]:
                raise conflict()
            db.execute(
                """UPDATE runs SET stage=?, img_key=coalesce(?,img_key), geo_key=coalesce(?,geo_key)
                WHERE id=?""",
                (
                    stage,
                    key if artifact == "img" else None,
                    key if artifact == "geo" else None,
                    row["id"],
                ),
            )

    def artifact(self, run, pass_no, kind):
        with self.projects.transaction(write=False) as db:
            row = _run(db, run)
            path = self.folder(run, pass_no) / f"{kind}.json"
            if (
                row["status"] != "PROCESSING"
                or row["pass_no"] != pass_no
                or row[kind + "_key"] != path.relative_to(self.work).as_posix()
            ):
                raise conflict()
            return path

    def processing(self):
        with self.projects.transaction(write=False) as db:
            return [
                row[0]
                for row in db.execute(
                    "SELECT client_id FROM runs WHERE status='PROCESSING'"
                )
            ]

    def complete(self, run, *, used, unused, error=None, model=None):
        with self.projects.transaction() as db:
            row = _run(db, run)
            if row["status"] in ("READY", "ERROR"):
                return
            if row["status"] != "PROCESSING" or (model is None) == (error is None):
                raise conflict()
            number = row["id"]
            photos = _frames(db, number)
            keys = {p["client_id"] for p in photos}
            if used & unused.keys() or used | unused.keys() != keys:
                raise wrong_selection()
            db.executemany(
                "UPDATE run_photos SET used=?,reason=? WHERE run_id=? AND photo_id=?",
                (
                    (
                        p["client_id"] in used,
                        unused.get(p["client_id"]),
                        number,
                        p["id"],
                    )
                    for p in photos
                ),
            )
            if model is not None:
                if (
                    model["project"] != row["owner"]
                    or len(used) < 3
                    or model["file"] != (self.folder(run, row["pass_no"]) / "model.glb")
                ):
                    raise conflict()
                report = model["mesh_check"]
                m, k = report["m"], report["k"]
                if (
                    report["reason"] != "consistent"
                    or mesh_decision(m, k) != "consistent"
                ):
                    raise conflict()
                db.execute(
                    """INSERT INTO models(run_id,file_key,size,sha256,checked_points,matched_points)
                       VALUES(?,?,?,?,?,?)""",
                    (
                        number,
                        model["file"].relative_to(self.work).as_posix(),
                        model["size"],
                        model["sha256"],
                        m,
                        k,
                    ),
                )
            db.execute(
                "UPDATE runs SET status=?,error=? WHERE id=?",
                (
                    "ERROR" if error else "READY",
                    encode(error) if error else None,
                    number,
                ),
            )

    def discard_unregistered(self, run, pass_no):
        """Не трогаем файл при неоднозначном исходе транзакции или чужой ссылке."""
        with self.projects.transaction() as db:
            row = _run(db, run)
            if row["status"] != "ERROR" or row["pass_no"] != pass_no:
                return
            folder = self.folder(run, pass_no)
            if folder.resolve() != folder:
                return
            for name in ("model.pending", "model.glb"):
                path = folder / name
                key = path.relative_to(self.work).as_posix()
                if db.execute(
                    "SELECT 1 FROM models WHERE run_id=? OR file_key=?",
                    (row["id"], key),
                ).fetchone():
                    continue
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    # Файл недоступен через API даже при блокировке удаления.
                    continue

    def fail(self, run, error):
        keys = self.status(run)["photoIds"]
        self.complete(
            run, used=set(), unused={k: error["message"] for k in keys}, error=error
        )

    def status(self, run, project=None, *, external=False):
        check_id(run)
        with self.projects.transaction(write=False) as db:
            row = _run(db, run, project)
            if external and project is None:
                raise missing_run()
            frames = _frames(db, row["id"])
            model = db.execute(
                "SELECT * FROM models WHERE run_id=?", (row["id"],)
            ).fetchone()
            return {
                "runId": run,
                "runNumber": row["id"],
                "projectId": row["owner"],
                "photoIds": [p["client_id"] for p in frames],
                "createdAt": row["created_at"],
                "status": row["status"],
                "currentStage": "MESH_GENERATION"
                if row["stage"] == "MESH_VERIFICATION"
                or (row["legacy"] and row["stage"] == "TEXTURING")
                else row["stage"],
                "stageDetail": row["stage"],
                "passNumber": row["pass_no"],
                "error": json.loads(row["error"]) if row["error"] else None,
                "usedPhotoIds": [p["client_id"] for p in frames if p["used"] == 1],
                "unusedPhotos": [
                    {"photoId": p["client_id"], "reason": p["reason"]}
                    for p in frames
                    if p["used"] == 0
                ],
                "modelSha256": model["sha256"] if model else None,
                "modelId": model["id"] if model else None,
                "modelUrl": f"/api/reconstructions/{run}/model?projectId={row['owner']}"
                if model
                else None,
            }

    def history(self, project):
        check_id(project)
        with self.projects.transaction(write=False) as db:
            owner = db.execute(
                "SELECT id FROM projects WHERE client_id=?", (project,)
            ).fetchone()
            if not owner:
                raise JobError(
                    404,
                    "missing_project",
                    "Проект не найден.",
                    "Проверьте выбранный проект.",
                )
            runs = db.execute(
                """SELECT r.client_id AS runId,r.id AS runNumber,r.created_at AS createdAt,
                   r.status,r.stage AS currentStage,r.pass_no AS passNumber,m.id AS modelId FROM runs r
                   LEFT JOIN models m ON m.run_id=r.id WHERE r.project_id=?
                   ORDER BY r.created_at DESC,r.id DESC""",
                (owner[0],),
            ).fetchall()
            current = next((r["runId"] for r in runs if r["status"] == "READY"), None)
            return {
                "projectId": project,
                "runs": [dict(r) for r in runs],
                "latestModelRunId": current,
            }

    def model_path(self, run, project):
        with self.projects.transaction(write=False) as db:
            row = _run(db, run, project)
            model = db.execute(
                "SELECT * FROM models WHERE run_id=?", (row["id"],)
            ).fetchone()
            if row["status"] != "READY" or not model:
                raise missing_run()
            path = self.work / model["file_key"]
            if (
                path != self.folder(run, row["pass_no"]) / "model.glb"
                or not path.is_file()
                or path.stat().st_size != model["size"]
            ):
                raise JobError(
                    500,
                    "missing_model",
                    "Файл модели недоступен.",
                    "Проверьте хранилище сервера.",
                )
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != model["sha256"]:
                    raise JobError(
                        500,
                        "damaged_model",
                        "Контрольная сумма модели не совпала.",
                        "Проверьте хранилище сервера и повторите построение.",
                    )
            return path
