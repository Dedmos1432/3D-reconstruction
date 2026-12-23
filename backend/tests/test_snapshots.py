"""Интеграция API, SQLite, файлов, очереди и отдельного обработчика."""

import asyncio
import hashlib
import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx
import numpy as np
from PIL import Image

from app.errors import JobError
from app.jobs import JobQueue
from app.main import app
from app.projects import ProjectStore
from app.reconstruction.models import RunConfig
from app.runs import parameters


def jpeg(n):
    raw = BytesIO()
    Image.new("RGB", (480, 480), (n * 30, 60, 40)).save(raw, "JPEG")
    return raw.getvalue()


def pair_jpegs(width, seed):
    # Контрольные текстуры для отрицательного теста, геометрия не подставляется.
    texture = np.random.default_rng(seed).integers(0, 256, (480, width), dtype=np.uint8)
    shifted = texture.copy()
    for band, shift in enumerate((8, 16, 32)):
        strip = slice(160 * band, 160 * (band + 1))
        shifted[strip] = np.roll(texture[strip], shift, axis=1)
    for pixels in (texture, shifted):
        raw = BytesIO()
        Image.fromarray(pixels).save(raw, format="JPEG", quality=90)
        yield raw.getvalue()


class SnapshotTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        # Сначала открываем каталог версии 0.5 и наполняем его до миграции.
        self.projects = ProjectStore(self.root)
        self.projects.create("p", "Кухня")
        self.projects.create("q", "Кухня")
        for i, key in enumerate("abc"):
            self.projects.add("p", key, BytesIO(jpeg(i)))
        self.projects.add("q", "foreign", BytesIO(jpeg(1)))
        self.queue = JobQueue(self.root)
        self.store = self.queue.store
        self.addCleanup(setattr, app.state, "jobs", getattr(app.state, "jobs", None))
        app.state.jobs = self.queue
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        self.addAsyncCleanup(self.client.aclose)
        self.url = "/api/projects/p/runs"

    async def start(self, run="r1", ids="abc", **fields):
        return await self.client.post(
            self.url, data={"runId": run, "photoIds": list(ids), **fields}
        )

    def test_migration_keeps_queued_series_and_legacy_defaults(self):
        previous = self.root / "previous"
        catalog = ProjectStore(previous)
        catalog.create("p", "Кухня")
        for i, photo in enumerate("abc"):
            catalog.add("p", photo, BytesIO(jpeg(i)))
        first_schema = Path(__file__).resolve().parents[1] / "app/runs.sql"
        settings = parameters(RunConfig(max_features=4096))
        with catalog.transaction() as db:
            db.executescript(first_schema.read_text(encoding="utf-8"))
            db.execute(
                """INSERT INTO runs(client_id,project_id,created_at,status,parameters,frame_count)
                   VALUES ('old',1,1,'QUEUED',?,3)""",
                (settings,),
            )
            db.execute("""INSERT INTO run_photos(run_id,project_id,photo_id,position)
                          SELECT 1,1,id,id-1 FROM photos""")
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
        migrated = JobQueue(previous)
        self.assertEqual(migrated.start_run("p", "old", list("abc"), RunConfig()), 1)
        self.assertEqual(migrated.store.claim(), "old")
        photos, cfg = migrated.store.inputs("old")
        self.assertEqual(cfg.max_features, 4096)
        self.assertEqual(
            [p.source.read_bytes() for p in photos], [jpeg(i) for i in range(3)]
        )
        with self.assertRaises(JobError):
            migrated.start_run("p", "old", list("abc"), RunConfig(max_features=8192))
        with catalog.transaction(write=False) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())

    async def test_img_matches_frozen_order_hashes_parameters_and_pass(self):
        await self.start()
        self.projects.include("p", "b", False)
        self.assertEqual(self.store.claim(), "r1")
        _, config = self.store.inputs("r1")
        params = config.model_dump()
        images = [
            {"photo_id": k, "sha256": hashlib.sha256(jpeg(i)).hexdigest()}
            for i, k in enumerate("abc")
        ]
        matches = self.store.matches_inputs
        self.assertTrue(matches("r1", 1, images, params))
        self.assertFalse(matches("r1", 2, images, params))
        self.assertFalse(matches("r1", 1, images[::-1], params))
        self.assertFalse(matches("r1", 1, images, {**params, "max_image_size": 2400}))
        images[0]["sha256"] = images[1]["sha256"]
        self.assertFalse(matches("r1", 1, images, params))

    async def test_insufficient_parallax_retains_photo_ids_without_model(self):
        self.projects.create("plane", "Плоская сцена")
        pixels = np.random.default_rng(17).integers(0, 256, (480, 640), dtype=np.uint8)
        for i, key in enumerate("xyz"):
            stream = BytesIO()
            Image.fromarray(np.roll(pixels, i * 8, axis=1)).save(stream, "JPEG")
            stream.seek(0)
            self.projects.add("plane", key, stream)
        self.url = "/api/projects/plane/runs"
        self.assertEqual((await self.start(ids="xyz")).status_code, 202)
        self.queue.start()
        try:
            await asyncio.to_thread(self.queue.wait_idle, 60)
        finally:
            await asyncio.to_thread(self.queue.close)
        state = self.store.status("r1")
        self.assertEqual(state["status"], "ERROR")
        self.assertEqual(state["currentStage"], "SFM")
        error = state["error"]
        self.assertEqual(error["code"], "triangulation_failed")
        self.assertIn("параллакс", error["action"])
        self.assertEqual(error["details"]["photoIds"], list("xyz"))
        self.assertEqual(error["details"]["passNumber"], 1)
        self.assertEqual(error["details"]["attempts"], 3)
        self.assertIsNone(state["modelUrl"])
        self.assertFalse((self.store.folder("r1") / "mvs").exists())

    async def test_damaged_original_reports_frame_without_retry(self):
        self.assertEqual((await self.start()).status_code, 202)
        with self.projects.transaction(write=False) as db:
            key = db.execute(
                "SELECT original FROM photos WHERE client_id='b'"
            ).fetchone()[0]
        # Изменяется только оригинал временного тестового проекта.
        (self.projects.root / key).write_bytes(jpeg(7))
        self.queue.start()
        try:
            await asyncio.to_thread(self.queue.wait_idle, 60)
        finally:
            await asyncio.to_thread(self.queue.close)
        state = self.store.status("r1")
        self.assertEqual(state["currentStage"], "PREPARATION")
        self.assertEqual(state["error"]["code"], "damaged_photo")
        self.assertEqual(state["error"]["details"], {"photoId": "b", "passNumber": 1})
        self.assertFalse(self.store.folder("r1", 2).exists())
        self.assertIsNone(state["modelUrl"])

    async def test_two_groups_one_retry_isolated_frame_and_persisted_keys(self):
        self.projects.create("series", "Разные группы")
        originals = [*pair_jpegs(2401, 33), *pair_jpegs(640, 77), jpeg(1)]
        ids = list("abcde")
        for key, raw in zip(ids, originals, strict=True):
            self.projects.add("series", key, BytesIO(raw))
        self.url = "/api/projects/series/runs"
        receipt = await self.start(ids=ids)
        self.assertEqual(receipt.status_code, 202)
        self.projects.include("series", "b", False)
        self.queue.start()
        try:
            await asyncio.to_thread(self.queue.wait_idle, 100)
        finally:
            await asyncio.to_thread(self.queue.close)
        status = (
            await self.client.get("/api/reconstructions/r1?projectId=series")
        ).json()
        self.assertEqual(status["status"], "ERROR")
        self.assertEqual(status["currentStage"], "MATCHING")
        self.assertEqual(status["passNumber"], 2, status)
        self.assertEqual(status["runNumber"], receipt.json()["runNumber"])
        self.assertEqual(status["photoIds"], ids)
        self.assertEqual(len(status["unusedPhotos"]), 5)
        self.assertEqual((await self.start(ids=ids)).json(), receipt.json())
        error = status["error"]
        self.assertEqual(error["code"], "insufficient_connectivity")
        self.assertEqual(error["details"]["components"], [["a", "b"], ["c", "d"]])
        self.assertEqual(error["details"]["isolated"], ["e"])
        self.assertEqual(error["details"]["excluded"][0]["code"], "no_features")
        self.assertIn("Группа 2 — кадры 3, 4", error["message"])
        self.assertIn("Без связей — 5", error["message"])
        self.assertIn("переход", error["action"])
        self.assertEqual(
            (
                await self.client.get("/api/reconstructions/r1/model?projectId=series")
            ).status_code,
            409,
        )
        with self.projects.transaction(write=False) as db:
            row = db.execute("SELECT * FROM runs").fetchone()
            self.assertIsNone(row["geo_key"])
        for number, key in enumerate(("first_img_key", "img_key"), 1):
            folder = self.store.folder("r1", number)
            self.assertEqual(self.root / row[key], folder / "img.json")
            packet = json.loads((folder / "img.json").read_text(encoding="utf8"))
            self.assertEqual(packet["runId"], "r1")
            self.assertEqual(packet["passNumber"], number)
            self.assertEqual(packet["eligible"], [])
            self.assertEqual(len(packet["pairs"]), 10)
            self.assertEqual(sum(p["connected"] for p in packet["pairs"]), 2)
            self.assertEqual(packet["images"][0]["width"], (1600, 2400)[number - 1])
            self.assertGreater(packet["images"][0]["feature_count"], 15)
            self.assertEqual(packet["images"][-1]["scale_x"], 1)
            for i, im in enumerate(packet["images"]):
                self.assertEqual(im["photo_id"], ids[i])
                self.assertEqual((folder / im["original"]).read_bytes(), originals[i])
            self.assertEqual((folder / "stage.txt").read_text(), "matching")
            self.assertFalse((folder / "sparse").exists())
            self.assertFalse((folder / "model.glb").exists())
        self.assertFalse(self.store.folder("r1", 3).exists())
        self.assertFalse(
            os.path.samefile(
                *(self.store.folder("r1", p) / "database.db" for p in (1, 2))
            )
        )
        with self.assertRaises(JobError):
            self.store.begin_second_pass("r1")
        self.assertEqual(JobQueue(self.root).store.status("r1"), status)

    async def test_editing_snapshot_and_disconnect(self):
        hashes = [hashlib.sha256(jpeg(i)).hexdigest() for i in range(3)]
        self.assertEqual((await self.start(photoHashes=hashes)).status_code, 202)
        self.projects.include("p", "c", False)
        self.projects.add("p", "d", BytesIO(jpeg(4)))
        self.assertEqual((await self.start()).status_code, 202)
        self.assertEqual((await self.start(ids="abd")).status_code, 409)
        self.assertEqual((await self.start("r2", "abd")).status_code, 202)
        self.assertEqual(self.store.status("r1")["photoIds"], list("abc"))
        self.assertEqual(self.store.status("r2")["photoIds"], list("abd"))
        self.assertEqual(self.store.count(), 2)
        self.assertFalse((self.store.root / "r1").exists())
        with self.projects.transaction(write=False) as db:
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
            for row in db.execute("SELECT parameters FROM runs"):
                self.assertEqual(
                    [p["max_image_size"] for p in json.loads(row[0])], [1600, 2400]
                )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM run_photos WHERE used IS NULL"
                ).fetchone()[0],
                6,
            )
        await self.client.aclose()
        restored = JobQueue(self.root)
        restored.start()
        try:
            self.assertNotEqual(restored.process.pid, os.getpid())
            await asyncio.to_thread(restored.wait_idle, 60)
        finally:
            await asyncio.to_thread(restored.close)
        for key, ids in (("r1", "abc"), ("r2", "abd")):
            state = restored.status(key, "p")
            self.assertEqual(state["status"], "ERROR")
            self.assertEqual(state["error"]["code"], "insufficient_connectivity")
            self.assertEqual(state["currentStage"], "MATCHING")
            self.assertEqual(len(state["unusedPhotos"]), 3)
            packet = restored.store.folder(key) / "img.json"
            data = json.loads(packet.read_text(encoding="utf8"))
            self.assertEqual(data["runId"], key)
            self.assertEqual(data["passNumber"], 1)
            self.assertEqual(
                [p["name"] for p in data["images"]], [k + ".jpg" for k in ids]
            )
        with self.projects.transaction(write=False) as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM runs WHERE img_key IS NOT NULL AND geo_key IS NULL"
                ).fetchone()[0],
                2,
            )
        self.assertEqual(self.store.history("p")["runs"][0]["runId"], "r2")

    async def test_stale_set_wrong_owner_and_rollback(self):
        for ids in ("ab", "aab", ["a", "b", "foreign"]):
            self.assertIn((await self.start(ids=ids)).status_code, (409, 422))
        self.assertEqual((await self.start(photoHashes=["wrong"] * 3)).status_code, 409)
        self.projects.add("p", "d", BytesIO(jpeg(3)))
        self.assertEqual((await self.start()).status_code, 409)
        self.assertEqual(
            (
                await self.start(ids="abcd", config='{"retry_image_size":800}')
            ).status_code,
            422,
        )
        with (
            patch("app.runs.TemporaryFile", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            self.queue.start_run("p", "r1", list("abcd"), RunConfig())
        self.assertEqual(self.store.history("p")["runs"], [])
        self.assertEqual(self.store.count(), 0)
        self.assertEqual((await self.start(ids="abcd")).status_code, 202)
        for suffix in ("", "/model"):
            base = "/api/reconstructions/r1" + suffix
            for query in ("", "?projectId=q"):
                self.assertEqual((await self.client.get(base + query)).status_code, 404)
        self.assertEqual(
            (await self.client.get("/api/reconstructions/r1?projectId=p")).status_code,
            200,
        )
        self.assertEqual(
            (await self.client.get(self.url)).json()["runs"][0]["status"], "QUEUED"
        )
        self.assertEqual(self.store.history("q")["runs"], [])

    async def test_snapshot_and_terminal_state_constraints(self):
        await self.start()
        for statement in (
            """INSERT INTO runs(client_id,project_id,created_at,status,parameters,frame_count)
               SELECT 'other',project_id,created_at,'READY',parameters,frame_count FROM runs""",
            "UPDATE runs SET parameters='[]'",
            "UPDATE runs SET status='READY'",
            "UPDATE run_photos SET position=20",
            "DELETE FROM run_photos",
            "UPDATE run_photos SET photo_id=4",
            "UPDATE photos SET original='new' WHERE id=1",
        ):
            with (
                self.assertRaises(sqlite3.IntegrityError),
                self.projects.transaction() as db,
            ):
                db.execute(statement)
        self.assertEqual(self.store.claim(), "r1")
        self.assertIsNone(self.store.claim())
        with self.assertRaises(JobError):
            self.store.checkpoint("r1", 2, "SFM")
        self.store.fail(
            "r1", {"code": "test", "message": "Отказ", "action": "Повторите запуск."}
        )
        with (
            self.assertRaises(sqlite3.IntegrityError),
            self.projects.transaction() as db,
        ):
            db.execute("UPDATE runs SET status='QUEUED',error=NULL,stage=NULL")
        self.assertIsNone(self.store.history("p")["latestModelRunId"])

    async def test_deletion_retries_after_restart_and_blocks_late_results(self):
        from app.jobs import finish

        self.assertEqual((await self.start()).status_code, 202)
        self.assertEqual(self.store.claim(), "r1")
        self.assertEqual((await self.start("waiting")).status_code, 202)
        folder = self.store.folder("r1")
        folder.mkdir(parents=True)
        import shutil

        remove = shutil.rmtree

        def blocked(path):
            if path.name == "r1":
                raise PermissionError
            remove(path)

        with patch("app.deletion.shutil.rmtree", side_effect=blocked):
            response = await self.client.delete("/api/projects/p")
        self.assertTrue(response.json()["cleanupPending"])
        with self.projects.transaction(write=False) as db:
            self.assertEqual(
                [tuple(r) for r in db.execute("SELECT * FROM cleanup")],
                [("p", "run", "r1")],
            )
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
        self.assertIsNone(self.store.claim())
        with self.assertRaises(JobError):
            finish(self.store, "r1", {})
        with self.assertRaises(JobError):
            self.projects.create("p", "Кухня")
        self.assertEqual((await self.start("late")).status_code, 404)
        with self.assertRaises(JobError):
            self.projects.include("q", "a", False)
        restored = JobQueue(self.root)
        restored.start()
        try:
            async with asyncio.timeout(30):
                while folder.exists():
                    await asyncio.sleep(0.05)
        finally:
            await asyncio.to_thread(restored.close)
        self.assertTrue(restored.delete_project("p"))
        self.assertFalse(folder.exists())
        self.assertEqual(self.projects.create("q", "Кухня")["includedIds"], ["foreign"])
        for key in "bc":
            self.projects.add("q", key, BytesIO(jpeg(3 if key == "b" else 4)))
        with self.assertRaises(JobError):
            restored.start_run("q", "R1", ["foreign", "b", "c"], RunConfig())

    async def test_damaged_report_at_restart_does_not_block_queue(self):
        await self.start()
        self.assertEqual(self.store.claim(), "r1")
        folder = self.store.folder("r1")
        folder.mkdir(parents=True)
        self.store.checkpoint("r1", 1, "SAVING")
        (folder / "result.json").write_bytes(b'{"runId":')
        (folder / "model.pending").write_bytes(b"incomplete")
        self.queue.start()
        try:
            state = (
                await self.client.get("/api/reconstructions/r1?projectId=p")
            ).json()
            self.assertEqual(state["status"], "ERROR")
            self.assertEqual(state["currentStage"], "SAVING")
            self.assertEqual(state["error"]["code"], "invalid_report")
            self.assertEqual(self.store.processing(), [])
            self.assertFalse((folder / "model.pending").exists())
            self.assertEqual(
                (
                    await self.client.get("/api/reconstructions/r1/model?projectId=p")
                ).status_code,
                409,
            )
            with self.projects.transaction(write=False) as db:
                self.assertEqual(
                    db.execute("SELECT count(*) FROM models").fetchone()[0], 0
                )
                self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
        finally:
            await asyncio.to_thread(self.queue.close)

    async def test_crashed_queue_restarts_and_releases_next_job(self):
        await self.start()
        await self.start("next")
        self.queue.start()
        try:
            async with asyncio.timeout(60):
                while not (self.store.folder("r1") / "diagnostics.log").exists():
                    await asyncio.sleep(0.02)
            old = self.queue.process
            old.kill()
            await asyncio.to_thread(self.queue.wait_idle, 60)
            self.assertNotEqual(old.pid, self.queue.process.pid)
            state = (
                await self.client.get("/api/reconstructions/r1?projectId=p")
            ).json()
            self.assertEqual(state["status"], "ERROR")
            self.assertEqual(state["error"]["code"], "interrupted")
            self.assertEqual(state["currentStage"], "MATCHING")
            self.assertEqual(len(state["unusedPhotos"]), 3)
            self.assertFalse((self.store.folder("r1") / "model.glb").exists())
            self.assertEqual(
                self.store.status("next")["error"]["code"], "insufficient_connectivity"
            )
            self.assertEqual(len(self.store.history("p")["runs"]), 2)
        finally:
            await asyncio.to_thread(self.queue.close)

    async def test_no_space_during_preparation_records_specific_frame(self):
        from app.jobs import execute_job

        await self.start()
        self.assertEqual(self.store.claim(), "r1")
        save = Image.Image.save

        def write(image, target, *args, **kwargs):
            if Path(target).name == "p000002.png":
                raise OSError(28, "Нет места")
            return save(image, target, *args, **kwargs)

        with patch.object(Image.Image, "save", write):
            execute_job(self.store, "r1")
        state = (await self.client.get("/api/reconstructions/r1?projectId=p")).json()
        self.assertEqual(state["currentStage"], "PREPARATION")
        self.assertEqual(state["error"]["code"], "storage_error")
        self.assertEqual(state["error"]["details"]["photoId"], "b")
        self.assertIsNone(state["modelId"])
        self.assertFalse((self.store.folder("r1") / "model.glb").exists())
        self.assertEqual(len(self.projects.create("p", "Кухня")["includedIds"]), 3)

    async def test_failed_retirement_rolls_back_markers_queue_and_metadata(self):
        self.assertEqual((await self.start()).status_code, 202)
        with self.projects.transaction() as db:
            db.execute("""CREATE TRIGGER block_delete BEFORE DELETE ON projects
                          BEGIN SELECT RAISE(ABORT, 'stop'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.queue.delete_project("p")
        with self.projects.transaction(write=False) as db:
            for table in ("deleted_projects", "deleted_runs", "cleanup"):
                self.assertEqual(
                    db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0
                )
        self.assertEqual(self.store.status("r1", "p")["photoIds"], list("abc"))
        self.assertEqual(self.store.claim(), "r1")
        photos, _ = self.store.inputs("r1")
        self.assertEqual(
            [photo.source.read_bytes() for photo in photos], [jpeg(i) for i in range(3)]
        )

    async def test_delete_during_calculation_preserves_other_project(self):
        for key, n in (("d", 0), ("e", 2)):
            self.projects.add("q", key, BytesIO(jpeg(n)))
        with self.projects.transaction(write=False) as db:

            def originals(db):
                return {
                    r[0]: (self.projects.root / r[0]).read_bytes()
                    for r in db.execute(
                        "SELECT original FROM photos JOIN projects ON projects.id=photos.project_id "
                        "WHERE projects.client_id='q'"
                    )
                }

            before = originals(db)
        self.assertEqual((await self.start()).status_code, 202)
        self.assertEqual((await self.start("waiting")).status_code, 202)
        self.queue.start()
        try:
            async with asyncio.timeout(60):
                while not (self.store.folder("r1") / "diagnostics.log").exists():
                    await asyncio.sleep(0.02)
            self.assertEqual(self.store.status("r1")["status"], "PROCESSING")
            for suffix in ("", "/model"):
                url = "/api/reconstructions/r1" + suffix
                self.assertEqual(
                    (await self.client.get(url + "?projectId=q")).status_code, 404
                )
            response = await self.client.delete("/api/projects/p")
            self.assertFalse(response.json()["cleanupPending"])
            self.assertFalse((self.store.root / "r1").exists())
            self.assertFalse((self.store.root / "waiting").exists())
            self.assertEqual(self.store.count(), 0)
            with self.projects.transaction(write=False) as db:
                self.assertEqual(originals(db), before)
            self.assertTrue(self.queue.process.is_alive())
        finally:
            await asyncio.to_thread(self.queue.close)

    def test_duplicate_submission_and_claim_are_atomic(self):
        def submit(_):
            return self.queue.start_run("p", "r1", list("abc"), RunConfig())

        with ThreadPoolExecutor(max_workers=3) as pool:
            self.assertEqual(len(set(pool.map(submit, range(3)))), 1)
            self.assertCountEqual(
                pool.map(lambda _: self.store.claim(), range(2)), [None, "r1"]
            )
        with self.projects.transaction(write=False) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM run_photos").fetchone()[0], 3
            )
