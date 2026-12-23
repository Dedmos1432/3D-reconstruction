import asyncio
import hashlib
import json
import os
import sqlite3
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import patch

import httpx
from PIL import Image

from app.jobs import JobQueue, finish
from app.main import app
from app.reconstruction.mesh_check import check_surface
from app.reconstruction.models import PipelineError
from app.reconstruction.pipeline import failure


def form(run="r1", project="project", levels=(20, 90, 190)):
    fields = [("projectId", (None, project)), ("runId", (None, run))]
    for i, level in enumerate(levels):
        stream = BytesIO()
        Image.new("RGB", (480, 480), (level, 20, 40)).save(stream, "JPEG")
        fields += [
            ("photoIds", (None, f"photo{i}")),
            ("photos", ("image.jpg", stream.getvalue(), "image/jpeg")),
        ]
    return fields


class JobTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.queue = JobQueue(self.root, capacity=1)
        self.addCleanup(setattr, app.state, "jobs", getattr(app.state, "jobs", None))
        app.state.jobs = self.queue
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        self.addAsyncCleanup(self.client.aclose)
        self.url = "/api/reconstructions"

    async def post(self, files):
        return await self.client.post(self.url, files=files)

    @skipUnless(
        os.getenv("SFM_TEST_IMAGES") and os.getenv("MVS_TEST") == "1",
        "Укажите папку JPEG в SFM_TEST_IMAGES и включите MVS_TEST=1",
    )
    async def test_real_model_after_restart_and_repeated_submission(self):
        fields = form(levels=(21,))
        for index, photo in enumerate(
            sorted(Path(os.environ["SFM_TEST_IMAGES"]).iterdir())
        ):
            if photo.suffix.lower() in {".jpg", ".jpeg"}:
                fields += [
                    ("photoIds", (None, f"real-{index}")),
                    ("photos", (photo.name, photo.read_bytes(), "image/jpeg")),
                ]
        self.queue.start()
        try:
            self.assertEqual((await self.post(fields)).status_code, 202)
            self.assertEqual((await self.client.get("/health")).status_code, 200)
            await asyncio.wait_for(asyncio.to_thread(self.queue.wait_idle), 300)
            state = (await self.client.get(self.url + "/r1?projectId=project")).json()
            self.assertEqual(state["status"], "READY", state["error"])
            self.assertGreaterEqual(len(state["usedPhotoIds"]), 3)
            self.assertIn("photo0", {item["photoId"] for item in state["unusedPhotos"]})
        finally:
            await asyncio.to_thread(self.queue.close)

        restored = JobQueue(self.root)
        app.state.jobs = restored
        restored.start()
        try:
            self.assertEqual((await self.post(fields)).status_code, 202)
            self.assertEqual(
                (await self.client.get(self.url + "/r1?projectId=project")).json(),
                state,
            )
            response = await self.client.get(state["modelUrl"])
            self.assertEqual(response.headers["X-Run-Id"], "r1")
            self.assertEqual(response.content[:4], b"glTF")
            self.assertEqual(
                hashlib.sha256(response.content).hexdigest(), state["modelSha256"]
            )
            self.assertIsNotNone(state["modelId"])
            with restored.store.projects.transaction(write=False) as db:
                row = db.execute("SELECT * FROM runs").fetchone()
                self.assertTrue((self.root / row["img_key"]).is_file())
                self.assertTrue((self.root / row["geo_key"]).is_file())
                path = (self.root / row["geo_key"]).with_name("result.json")
                result = json.loads(path.read_text(encoding="utf8"))
                check = result["stats"]["mesh_check"]
                self.assertEqual(check["reason"], "consistent")
                self.assertGreaterEqual(check["m"], 15)
                self.assertGreaterEqual(check["k"] * 5, check["m"] * 4)
                counts = db.execute(
                    "SELECT checked_points,matched_points FROM models WHERE run_id=?",
                    (row["id"],),
                ).fetchone()
                self.assertEqual(tuple(counts), (check["m"], check["k"]))
                self.assertEqual(
                    db.execute("SELECT count(*) FROM models").fetchone()[0], 1
                )
                self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
            for statement in ("DELETE FROM models", "UPDATE models SET size=1"):
                with (
                    self.assertRaises(sqlite3.IntegrityError),
                    restored.store.projects.transaction() as db,
                ):
                    db.execute(statement)
            wrong = await self.client.get(self.url + "/r1/model?projectId=another")
            self.assertEqual(wrong.status_code, 404)
            # Вторая попытка на однотонных снимках должна дать реальный отказ.
            catalog = restored.store.projects
            for key in state["photoIds"]:
                catalog.include("project", key, False)
            for i, (_, (_, content, _)) in enumerate(form()[3::2]):
                catalog.add("project", f"blank{i}", BytesIO(content))
            sent = await self.client.post(
                "/api/projects/project/runs",
                data={"runId": "r2", "photoIds": ["blank0", "blank1", "blank2"]},
            )
            self.assertEqual(sent.status_code, 202, sent.text)
            await asyncio.to_thread(restored.wait_idle, 60)
            self.assertEqual(restored.status("r2")["status"], "ERROR")
            self.assertEqual(
                restored.store.history("project")["latestModelRunId"], "r1"
            )
            self.assertEqual(
                (await self.client.get(state["modelUrl"])).content, response.content
            )
            removed = await self.client.delete("/api/projects/project")
            self.assertFalse(removed.json()["cleanupPending"])
            self.assertEqual(
                (await self.client.get(state["modelUrl"])).status_code, 404
            )
            with catalog.transaction(write=False) as db:
                self.assertEqual(
                    db.execute("SELECT COUNT(*) FROM models").fetchone()[0], 0
                )
                self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
        finally:
            await asyncio.to_thread(restored.close)

    async def test_invalid_content_ids_count_and_config(self):
        for fields in (
            form("../r"),
            form(levels=(10, 20)),
            form(levels=(10, 20, 20)),
            form()[:-1],
            form() + [("config", (None, '{"ratio":2}'))],
            form()[:-1] + [("photos", ("bad.jpg", b"bad", "image/jpeg"))],
            form()[:-2] + [("photoIds", (None, "photo0")), form()[-1]],
        ):
            with self.subTest(fields=fields[0]):
                self.assertEqual((await self.post(fields)).status_code, 422)
        self.assertEqual(list(self.queue.root.iterdir()), [])
        self.assertEqual(
            (await self.client.get(self.url + "/r1?projectId=project")).status_code, 404
        )

    async def test_idempotency_conflict_capacity_and_disk_recovery(self):
        for _ in range(2):
            response = await self.post(form())
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json()["runId"], "r1")
        self.assertEqual(self.queue.store.count(queued_only=True), 1)
        for suffix in ("", "/model"):
            self.assertEqual(
                (await self.client.get(self.url + "/r1" + suffix)).status_code, 404
            )
        self.assertEqual((await self.post(form(project="another"))).status_code, 409)
        self.assertEqual((await self.post(form(levels=(5, 6, 7)))).status_code, 409)
        self.assertEqual((await self.post(form("r2"))).status_code, 429)
        self.assertEqual(
            (await self.client.get(self.url + "/r1?projectId=project")).json()[
                "status"
            ],
            "QUEUED",
        )
        self.assertEqual(
            (
                await self.client.get(self.url + "/r1/model?projectId=project")
            ).status_code,
            409,
        )
        recovered = JobQueue(self.root)
        app.state.jobs = recovered
        recovered.start()
        try:
            await asyncio.wait_for(asyncio.to_thread(recovered.wait_idle), 60)
            state = (await self.client.get(self.url + "/r1?projectId=project")).json()
            self.assertEqual(state["status"], "ERROR")
            self.assertEqual(state["error"]["code"], "insufficient_connectivity")
            self.assertEqual(
                {p["photoId"] for p in state["unusedPhotos"]}, set(state["photoIds"])
            )
            self.assertEqual((await self.post(form())).status_code, 202)
            self.assertEqual(
                (await self.client.get(self.url + "/r1?projectId=project")).json(),
                state,
            )
            self.assertEqual(
                (
                    await self.client.get(self.url + "/r1/model?projectId=project")
                ).status_code,
                409,
            )
        finally:
            await asyncio.to_thread(recovered.close)

    async def test_rejected_mesh_keeps_diagnostics_after_restart(self):
        self.assertEqual((await self.post(form())).status_code, 202)
        store = self.queue.store
        self.assertEqual(store.claim(), "r1")
        store.checkpoint("r1", 1, "MESH_VERIFICATION")
        progress = (await self.client.get(self.url + "/r1?projectId=project")).json()
        self.assertEqual(progress["currentStage"], "MESH_GENERATION")
        self.assertEqual(progress["stageDetail"], "MESH_VERIFICATION")
        registered = ["p000001", "p000002", "p000003"]
        sparse = {"points": [], "cameras": [], "registered": registered}
        with self.assertRaises(PipelineError) as error:
            check_surface([], [], sparse, {})
        result = failure("r1", "mesh_verification", error.exception)
        result.update(passNumber=1, registered=registered)
        finish(store, "r1", result)
        app.state.jobs = JobQueue(self.root)
        state = (await self.client.get(self.url + "/r1?projectId=project")).json()
        self.assertEqual(state["status"], "ERROR")
        self.assertEqual(state["currentStage"], "MESH_GENERATION")
        self.assertEqual(state["error"]["code"], "mesh_verification_failed")
        details = state["error"]["details"]
        self.assertEqual(details["reason"], "too_few_points")
        self.assertEqual((details["m"], details["k"]), (0, 0))
        self.assertEqual(details["photoIds"], state["photoIds"])
        self.assertEqual(details["passNumber"], 1)
        self.assertIsNone(state["modelId"])
        self.assertIsNone(state["modelUrl"])
        self.assertEqual(
            (
                await self.client.get(self.url + "/r1/model?projectId=project")
            ).status_code,
            409,
        )

    async def test_interrupted_worker_never_publishes_partial_model(self):
        await self.post(form())
        self.assertEqual(self.queue.store.claim(), "r1")
        folder = self.queue.store.folder("r1")
        folder.mkdir(parents=True)
        self.queue.store.checkpoint("r1", 1, "MESH_GENERATION")
        (folder / "model.glb").write_bytes(b"incomplete")
        self.assertEqual(self.queue.status("r1")["currentStage"], "MESH_GENERATION")
        recovered = JobQueue(self.root)
        app.state.jobs = recovered
        with patch("app.jobs.process_run") as compute:
            recovered.start()
            await asyncio.to_thread(recovered.close)
            compute.assert_not_called()
        self.assertEqual(recovered.status("r1")["error"]["code"], "interrupted")
        self.assertEqual(
            (
                await self.client.get(self.url + "/r1/model?projectId=project")
            ).status_code,
            409,
        )
