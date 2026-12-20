import json
import os
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, skipUnless

import httpx
import pycolmap
from PIL import Image, ImageOps

from app.main import app
from app.reconstruction.glb import validate_glb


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

    async def test_reconstruction_failure_returns_json_instead_of_a_file(self):
        response = await self.client.post("/reconstruct")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.headers["content-type"], "application/json")
        body = response.json()
        self.assertEqual(body["error"]["code"], "too_few_images")
        self.assertNotIn("model", body)
        self.assertFalse((self.root / body["runId"] / "model.glb").exists())

    @skipUnless(
        os.getenv("SFM_TEST_IMAGES") and os.getenv("MVS_TEST") == "1",
        "Укажите папку JPEG в SFM_TEST_IMAGES и включите MVS_TEST=1",
    )
    async def test_real_jpegs_to_embedded_model_with_unregistered_view(self):
        blank = BytesIO()
        Image.new("L", (480, 480)).save(blank, "JPEG")
        files = [("photos", ("blank.jpg", blank.getvalue(), "image/jpeg"))]
        for path in sorted(Path(os.environ["SFM_TEST_IMAGES"]).iterdir()):
            if path.suffix.lower() in {".jpg", ".jpeg"}:
                files.append(("photos", (path.name, path.read_bytes(), "image/jpeg")))
        response = await self.client.post(
            "/reconstruct", files=files, data={"config": '{"max_image_size":512}'}
        )
        self.assertEqual(response.status_code, 200, response.content[:512])
        self.assertEqual(response.headers["content-type"], "model/gltf-binary")
        self.assertEqual(response.headers["X-Model-Scale"], "relative")
        root = self.root / response.headers["X-Run-Id"]
        result = json.loads((root / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "success")
        self.assertIn("blank.jpg", [row["name"] for row in result["unregistered"]])
        model = root / result["model"]
        self.assertEqual(model.read_bytes(), response.content)
        self.assertEqual(validate_glb(model), result["stats"]["glb"])
        self.assertGreater(result["stats"]["dense_points"], 0)
        self.assertGreater(result["stats"]["textured_faces"], 0)
        directory = root / "mvs"
        for name in ("sfm", "img"):
            self.assertTrue((root / f"{name}.json").is_file())
        for name in (
            "scene.mvs",
            "fused.ply",
            "dense.ply",
            "mesh.ply",
            "textured.obj",
            "textured.mtl",
        ):
            self.assertGreater((directory / name).stat().st_size, 0)
        count = len(result["registered"])
        for folder in (directory, directory / "raw_depth"):
            self.assertEqual(len(list(folder.glob("depth*.dmap"))), count)
        cameras = pycolmap.Reconstruction(directory / "calibrated")
        self.assertEqual(cameras.num_reg_images(), count)
        self.assertFalse((directory / "original_resolution" / "p000001.png").exists())
        for image_id in cameras.reg_image_ids():
            image = cameras.image(image_id)
            with Image.open(
                root / "originals" / Path(image.name).with_suffix(".jpg")
            ) as original:
                self.assertEqual(
                    (image.camera.width, image.camera.height),
                    ImageOps.exif_transpose(original).size,
                )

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
            Image.new("RGB", (480, 480), (80 * i, 0, 0)).save(data, "JPEG")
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
