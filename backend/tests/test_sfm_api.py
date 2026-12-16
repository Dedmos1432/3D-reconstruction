import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase

import httpx
from PIL import Image

from app.main import app


class SfmApiTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.addCleanup(setattr, app.state, "work_dir", app.state.work_dir)
        self.root = Path(temporary.name)
        app.state.work_dir = self.root
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        self.addAsyncCleanup(self.client.aclose)

    async def test_invalid_config_does_not_start_worker(self):
        response = await self.client.post("/sfm", data={"config": '{"ratio":1.8}'})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "invalid_config")
        self.assertFalse(list(self.root.iterdir()))

    async def test_invalid_form_reports_russian_instructions(self):
        response = await self.client.post("/sfm", data={"photos": "room.jpg"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "invalid_request")

    async def test_bad_jpeg_response_contains_no_native_logs_or_paths(self):
        response = await self.client.post(
            "/sfm", files={"photos": ("broken.jpg", b"bad", "image/jpeg")}
        )
        self.assertEqual(response.status_code, 422)
        body = response.json()
        self.assertEqual(body["error"]["code"], "invalid_jpeg")
        self.assertEqual(body["error"]["details"]["photo"], "broken.jpg")
        self.assertNotIn("Traceback", response.text)
        self.assertNotIn(str(self.root), response.text)

    async def test_multipart_files_and_config_reach_the_same_pipeline(self):
        files = []
        for i in range(3):
            data = BytesIO()
            Image.new("RGB", (64, 64), (80 * i, 0, 0)).save(data, "JPEG")
            files.append(("photos", (f"{i}.jpg", data.getvalue(), "image/jpeg")))
        response = await self.client.post(
            "/sfm", files=files, data={"config": '{"min_inliers":24}'}
        )
        body = response.json()
        self.assertEqual(response.status_code, 422)
        self.assertEqual(body["error"]["code"], "insufficient_connectivity")
        self.assertEqual(body["stats"]["pairs"], 3)
        folder = self.root / body["runId"]
        packet = json.loads((folder / "img.json").read_text(encoding="utf-8"))
        self.assertEqual(packet["config"]["min_inliers"], 24)
        self.assertEqual(packet["runId"], body["runId"])
        self.assertEqual(len(packet["isolated"]), 3)
