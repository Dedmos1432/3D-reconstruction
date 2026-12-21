"""Для положительной проверки нужны исходные JPEG с реальным параллаксом."""

import json
import math
import os
from io import BytesIO
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

import numpy as np
import pycolmap
from PIL import Image

from app.reconstruction.geometry_verification import symmetric_errors
from app.reconstruction.models import PhotoInput, RunConfig
from app.reconstruction.pipeline import run_sfm
from app.reconstruction.quality import filter_model


@skipUnless(os.getenv("SFM_TEST_IMAGES"), "Укажите папку JPEG в SFM_TEST_IMAGES")
class RealSeriesTests(TestCase):
    def test_second_pass_from_originals_reaches_real_sfm(self):
        # Серия кухни невелика. Явно уменьшаем первый проход для этого опыта.
        photos = [
            PhotoInput(path.name, path)
            for path in sorted(Path(os.environ["SFM_TEST_IMAGES"]).iterdir())
            if path.suffix.lower() in {".jpg", ".jpeg"}
        ]
        blank = BytesIO()
        Image.new("L", (1601, 480)).save(blank, "JPEG")
        blank.seek(0)
        photos.append(PhotoInput("blank.jpg", blank))
        with TemporaryDirectory() as directory:
            result = run_sfm(photos, Path(directory), RunConfig(max_image_size=64))
            self.assertEqual(result["status"], "success", result.get("error"))
            self.assertEqual(result["passNumber"], 2)
            root = Path(directory) / result["runId"]
            first = json.loads((root / "img.json").read_text(encoding="utf8"))
            second = json.loads((root / result["img"]).read_text(encoding="utf8"))
            self.assertEqual(first["error"]["code"], "insufficient_connectivity")
            self.assertEqual(second["config"]["max_image_size"], 2400)
            self.assertEqual(len(second["components"]), 1)
            self.assertEqual(
                [im["sha256"] for im in first["images"]],
                [im["sha256"] for im in second["images"]],
            )
            self.assertTrue((root / result["cloud"]).is_file())
            self.assertTrue((root / result["sparse"] / "cameras.bin").is_file())
            self.assertFalse((root / "sparse").exists())
            self.assertEqual(result["unregistered"][-1]["name"], "blank.jpg")

    def test_colmap_uses_verified_pairs_and_exports_one_consistent_model(self):
        source = Path(os.environ["SFM_TEST_IMAGES"])
        photos = [
            PhotoInput(path.name, path)
            for path in sorted(source.iterdir())
            if path.suffix.lower() in {".jpg", ".jpeg"}
        ]
        blank = BytesIO()
        Image.new("L", (640, 480), 10).save(blank, "JPEG")
        blank.seek(0)
        photos.append(PhotoInput("isolated.jpg", blank))
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        config = RunConfig()
        result = run_sfm(photos, Path(temp.name), config)
        self.assertEqual(result["status"], "success", result.get("error"))
        root = Path(temp.name) / result["runId"]
        self.assertEqual(len(result["registered"]), len(result["cameras"]))
        self.assertGreaterEqual(len(result["registered"]), 3)
        self.assertEqual(result["stats"]["models"], 1)
        attempts = result["stats"]["initial_pairs"]
        unique = {tuple(sorted(a["image_ids"])) for a in attempts}
        self.assertEqual(len(unique), len(attempts))
        self.assertEqual(sum(a["accepted"] for a in attempts), 1)
        self.assertIn(
            "isolated.jpg",
            [im["name"] for im in result["unregistered"] if im["code"] == "isolated"],
        )

        packet = json.loads((root / "img.json").read_text(encoding="utf-8"))
        ids = {im["id"]: im["image_id"] for im in packet["images"]}
        self.assertEqual(len(packet["pairs"]), len(ids) * (len(ids) - 1) // 2)
        self.assertEqual(packet["passNumber"], 1)
        self.assertEqual(packet["runId"], result["runId"])
        self.assertEqual(packet["excluded"][-1]["code"], "no_features")
        with pycolmap.Database.open(root / packet["database"]) as db:
            for im in packet["images"]:
                idx = im["image_id"]
                count = im["feature_count"]
                self.assertLessEqual(count, 8192)
                if count:
                    desc = db.read_descriptors(idx).data
                    self.assertEqual(desc.shape, (count, 128))
                    self.assertEqual(desc.dtype, np.uint8)
                    xy = db.read_keypoints(idx)
                    self.assertTrue(np.isfinite(xy).all())
                    self.assertTrue(
                        ((xy >= 0) & (xy < (im["width"], im["height"]))).all()
                    )
                    self.assertEqual(im["camera_id"], db.read_image(idx).camera_id)
            for pair in packet["pairs"]:
                i, j = (ids[p] for p in pair["images"])
                self.assertEqual(db.exists_two_view_geometry(i, j), pair["connected"])
                if not pair["connected"]:
                    self.assertEqual(len(pair["confirmed_indices"]), pair["confirmed"])
                    continue
                self.assertIsNotNone(pair["homography"])
                self.assertIsNone(pair["confirmed_indices"])
                geometry = db.read_two_view_geometry(i, j)
                inliers = geometry.inlier_matches
                self.assertGreaterEqual(len(inliers), config.min_inliers)
                self.assertEqual(len(inliers), pair["confirmed"])
                a = db.read_keypoints(i)[inliers[:, 0], :2]
                b = db.read_keypoints(j)[inliers[:, 1], :2]
                distances = symmetric_errors(geometry.F, a, b)
                self.assertLessEqual(distances.max(), config.geometry_error_px)

        model = pycolmap.Reconstruction(root / result["sparse"])
        ply = pycolmap.Reconstruction()
        ply.import_PLY(root / result["cloud"])
        self.assertTrue(model.is_valid())
        self.assertGreater(model.num_points3D(), 0)
        self.assertEqual(model.num_points3D(), ply.num_points3D())
        self.assertEqual(model.num_points3D(), len(result["points"]))
        self.assertEqual(model.num_reg_images(), len(result["registered"]))
        for view in result["cameras"]:
            image = model.image(view["image_id"])
            pose = image.cam_from_world()
            self.assertEqual(ids[view["photo_id"]], image.image_id)
            np.testing.assert_allclose(view["K"], image.camera.calibration_matrix())
            np.testing.assert_allclose(view["R"], pose.rotation.matrix())
            np.testing.assert_allclose(view["t"], pose.translation)
            np.testing.assert_allclose(view["params"], image.camera.params)
        for record in result["points"]:
            point = model.point3D(record["id"])
            np.testing.assert_allclose(point.xyz, record["xyz"])
            centers = []
            saved = {
                (o["image_id"], o["point2D_idx"]): o for o in record["observations"]
            }
            self.assertEqual(len(saved), len(point.track.elements))
            for obs in point.track.elements:
                item = saved[obs.image_id, obs.point2D_idx]
                self.assertEqual(ids[item["photo_id"]], obs.image_id)
                self.assertGreater(item["depth"], 0)
                self.assertLessEqual(item["error_px"], 4)
                image = model.image(obs.image_id)
                self.assertGreater((image.cam_from_world() * point.xyz)[2], 0)
                error = (
                    image.project_point(point.xyz) - image.point2D(obs.point2D_idx).xy
                )
                self.assertLessEqual(
                    np.linalg.norm(error), config.reprojection_error_px
                )
                self.assertAlmostEqual(
                    item["error_px"], float(np.linalg.norm(error)), places=6
                )
                np.testing.assert_array_equal(
                    item["xy"], image.point2D(obs.point2D_idx).xy
                )
                centers.append(image.projection_center())
            angle = max(
                pycolmap.calculate_triangulation_angle(a, b, point.xyz)
                for a, b in combinations(centers, 2)
            )
            self.assertGreaterEqual(math.degrees(angle), config.min_angle_deg)
            self.assertAlmostEqual(math.degrees(angle), record["max_angle_deg"])

        # Повреждение одного наблюдения реальной точки не уничтожает два других.
        for item in result["points"]:
            views = item["observations"]
            if len(views) < 3:
                continue
            a, b = [model.image(v["image_id"]).projection_center() for v in views[:2]]
            if (
                math.degrees(pycolmap.calculate_triangulation_angle(a, b, item["xyz"]))
                < 1
            ):
                continue
            bad = views[-1]
            model.image(bad["image_id"]).point2D(bad["point2D_idx"]).xy = np.array(
                [10000.0, 10000.0]
            )
            filtered = filter_model(
                model, config, {}, photo_ids={v: k for k, v in ids.items()}
            )
            updated = next(p for p in filtered if p["id"] == item["id"])
            self.assertEqual(updated["track_length"], len(views) - 1)
            self.assertTrue(model.is_valid())
            break
