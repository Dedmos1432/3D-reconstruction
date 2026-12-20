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
from PIL import Image

from app.errors import JobError
from app.jobs import JobQueue
from app.main import app
from app.projects import ProjectStore
from app.reconstruction.models import RunConfig


def jpeg(n):
    raw = BytesIO()
    Image.new("RGB", (480, 480), (n * 30, 60, 40)).save(raw, "JPEG")
    return raw.getvalue()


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
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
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
