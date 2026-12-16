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


@skipUnless(os.getenv("SFM_TEST_IMAGES"), "Укажите папку JPEG в SFM_TEST_IMAGES")
class RealSeriesTests(TestCase):
    def test_colmap_uses_verified_pairs_and_exports_one_consistent_model(self):
        source = Path(os.environ["SFM_TEST_IMAGES"])
        photos = [
            PhotoInput(path.name, path)
            for path in sorted(source.iterdir())
            if path.suffix.lower() in {".jpg", ".jpeg"}
        ]
        blank = BytesIO()
        Image.new("L", (160, 100), 10).save(blank, "JPEG")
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
        self.assertIn(
            "isolated.jpg",
            [im["name"] for im in result["unregistered"] if im["code"] == "isolated"],
        )

        packet = json.loads((root / "img.json").read_text(encoding="utf-8"))
        ids = {im["id"]: im["image_id"] for im in packet["images"]}
        self.assertEqual(len(packet["pairs"]), len(ids) * (len(ids) - 1) // 2)
        with pycolmap.Database.open(root / packet["database"]) as db:
            for pair in packet["pairs"]:
                i, j = (ids[p] for p in pair["images"])
                self.assertEqual(db.exists_two_view_geometry(i, j), pair["connected"])
                if not pair["connected"]:
                    continue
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
            for obs in point.track.elements:
                image = model.image(obs.image_id)
                self.assertGreater((image.cam_from_world() * point.xyz)[2], 0)
                error = (
                    image.project_point(point.xyz) - image.point2D(obs.point2D_idx).xy
                )
                self.assertLessEqual(
                    np.linalg.norm(error), config.reprojection_error_px
                )
                centers.append(image.projection_center())
            angle = max(
                pycolmap.calculate_triangulation_angle(a, b, point.xyz)
                for a, b in combinations(centers, 2)
            )
            self.assertGreaterEqual(math.degrees(angle), config.min_angle_deg)
