import json
import os
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import patch

import httpx
import numpy as np
import pycolmap
import trimesh
from PIL import Image, ImageOps
from plyfile import PlyData

from app.main import app
from app.reconstruction.depth import DepthMap, check_calibration
from app.reconstruction.glb import validate_glb
from app.reconstruction.models import PipelineError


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
        with TemporaryDirectory() as isolated:
            standalone = Path(isolated) / "model.glb"
            standalone.write_bytes(response.content)
            with (
                patch(
                    "trimesh.resolvers.FilePathResolver.get", side_effect=AssertionError
                ) as external,
                patch("socket.socket.connect", side_effect=AssertionError) as network,
            ):
                scene = trimesh.load_scene(
                    standalone, process=False, allow_remote=False
                )
                for part in scene.geometry.values():
                    image = part.visual.material.baseColorTexture
                    self.assertIsNotNone(image)
                    self.assertLessEqual(max(image.size), 4096)
                    uv = part.visual.uv
                    self.assertTrue(((0 <= uv) & (uv <= 1)).all())
                    samples = uv[part.faces].mean(axis=1)
                    pixels = np.minimum(
                        np.array(image.size) - 1,
                        (
                            samples * [image.width, -image.height] + [0, image.height]
                        ).astype(int),
                    )
                    rgb = np.asarray(image)[pixels[:, 1], pixels[:, 0]]
                    self.assertGreater(np.unique(rgb, axis=0).shape[0], 1)
                external.assert_not_called()
                network.assert_not_called()
                self.assertEqual(len(scene.geometry), 1)
        self.assertEqual(result["stats"]["glb"]["textures"], 1)
        self.assertGreater(result["stats"]["dense_points"], 0)
        self.assertGreater(result["stats"]["textured_faces"], 0)
        report = result["stats"]["mesh_check"]
        self.assertEqual(report["reason"], "consistent")
        self.assertEqual(report["m"], result["stats"]["points"])
        self.assertGreaterEqual(report["m"], 15)
        self.assertGreaterEqual(report["k"] * 5, report["m"] * 4)
        self.assertEqual(
            sum(
                report[key] for key in ("missed", "outside", "occluded", "reprojection")
            ),
            report["m"] - report["k"],
        )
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

        geo = json.loads((root / "geo.json").read_text(encoding="utf8"))
        self.assertEqual((geo["runId"], geo["passNumber"]), (root.name, 1))
        self.assertEqual(set(geo["originals"]), set(result["registered"]))
        self.assertEqual({f["id"] for f in geo["frames"]}, set(geo["registered"]))
        self.assertTrue((root / geo["cloud"]).is_file())
        sfm = json.loads((root / geo["sparse_observations"]).read_text(encoding="utf8"))
        self.assertTrue(all(len(p["observations"]) >= 2 for p in sfm["points"]))
        dense = PlyData.read(root / geo["dense"], mmap=False)["vertex"].data
        xyz = np.column_stack([dense[k] for k in ("x", "y", "z")])
        obs = np.load(root / geo["dense_observations"], allow_pickle=False)
        self.assertEqual(len(xyz), result["stats"]["dense_points"])
        self.assertTrue(np.isfinite(xyz).all())
        self.assertEqual(set(np.unique(obs["image_id"])), set(cameras.reg_image_ids()))
        self.assertLess(int(obs["point_index"].max()), len(xyz))
        self.assertTrue(
            (np.bincount(obs["point_index"], minlength=len(xyz)) >= 2).all()
        )
        model = pycolmap.Reconstruction(directory / "undistorted/sparse")
        for frame in geo["frames"]:
            idx = frame["image_id"]
            source = frame["camera"]
            k = np.array(source["K"])
            inverse = np.linalg.inv(frame["oriented_to_working"])
            self.assertGreater(inverse[0, 0], 1)
            np.testing.assert_allclose(
                cameras.image(idx).camera.calibration_matrix(), inverse @ k
            )
            self.assertTrue((root / frame["original"]).is_file())
            self.assertTrue((root / frame["undistorted"]["image"]).is_file())
            view = DepthMap.read(root / frame["depth"]["file"])
            self.assertEqual(view.name, model.image(idx).name)
            part = obs[obs["image_id"] == idx]
            indices = part["point_index"]
            self.assertEqual(len(indices), len(np.unique(indices)))
            uv, z = view.project(xyz[indices])
            np.testing.assert_array_equal(
                (uv + 0.5).astype(np.uint32), np.column_stack([part["x"], part["y"]])
            )
            np.testing.assert_allclose(z, part["z_projected"])
            np.testing.assert_array_equal(
                view.depth[part["y"], part["x"]], part["z_map"]
            )
            self.assertTrue((z > 0).all() and (part["z_map"] > 0).all())
            self.assertTrue((np.abs(z - part["z_map"]) / z <= 0.01).all())
            view.k[0, 2] += 0.5
            with self.assertRaises(PipelineError) as error:
                check_calibration(view, model.image(idx))
            self.assertEqual(error.exception.error["code"], "depth_camera_mismatch")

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
