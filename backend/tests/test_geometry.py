"""REC_001 и REC_002. До mapper используем реальные рабочие PNG и БД COLMAP."""

import copy
import hashlib
import json
import sqlite3
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import pycolmap
from PIL import Image

from app.reconstruction.calibration import (
    set_intrinsics,
    to_working,
    working_intrinsics,
)
from app.reconstruction.image_graph import build_graph
from app.reconstruction.img_validation import validate_img
from app.reconstruction.models import PhotoInput, PipelineError, RunConfig
from app.reconstruction.pipeline import _prepare_inputs
from app.reconstruction.sfm import reconstruct
from app.reconstruction.workspace import Workspace, save_json


class CalibrationTests(TestCase):
    def test_original_and_working_are_scaled_exactly_once(self):
        frame = {
            "original_size": [4000, 3000],
            "orientation": 1,
            "oriented_size": [4000, 3000],
            "width": 1600,
            "height": 1200,
            "scale_x": 0.4,
            "scale_y": 0.4,
        }
        point = to_working(frame, "original") @ [1000, 500, 1]
        np.testing.assert_allclose(point, [400, 200, 1])
        np.testing.assert_allclose(to_working(frame, "working") @ point, point)
        frame["calibration"] = {
            "space": "original",
            "fx": 3000,
            "fy": 3100,
            "cx": 1000,
            "cy": 700,
        }
        expected = [[1200, 0, 400], [0, 1240, 280], [0, 0, 1]]
        np.testing.assert_allclose(working_intrinsics(frame), expected)
        frame["calibration"] = {
            "space": "working",
            "fx": 1200,
            "fy": 1240,
            "cx": 400,
            "cy": 280,
        }
        np.testing.assert_allclose(working_intrinsics(frame), expected)
        with self.assertRaises(ValueError):
            to_working(frame, "unknown")

    def test_all_exif_orientations_pixel_centers_and_independent_axes(self):
        corners = [
            (0.5, 0.5),
            (3.5, 0.5),
            (3.5, 2.5),
            (0.5, 2.5),
            (0.5, 0.5),
            (2.5, 0.5),
            (2.5, 3.5),
            (0.5, 3.5),
        ]
        for orientation, corner in enumerate(corners, 1):
            size = [4, 3] if orientation < 5 else [3, 4]
            frame = {
                "original_size": [4, 3],
                "oriented_size": size,
                "orientation": orientation,
                "width": size[0],
                "height": size[1],
                "scale_x": 1,
                "scale_y": 1,
            }
            np.testing.assert_allclose(
                to_working(frame, "original") @ [0.5, 0.5, 1], [*corner, 1]
            )
        frame.update(
            orientation=6,
            width=2,
            height=2,
            scale_x=2 / 3,
            scale_y=0.5,
            calibration={"space": "original", "fx": 4, "fy": 6, "cx": 1, "cy": 0.75},
        )
        k = working_intrinsics(frame)
        np.testing.assert_allclose(k, [[4, 0, 1.5], [0, 2, 0.5], [0, 0, 1]])
        camera = pycolmap.Camera.create_from_model_name(1, "SIMPLE_RADIAL", 3, 2, 2)
        set_intrinsics(camera, k)
        np.testing.assert_allclose(camera.calibration_matrix(), k)
        self.assertTrue(camera.verify_params())


class PacketTests(TestCase):
    @classmethod
    def setUpClass(cls):
        folder = TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        root = Path(folder.name) / "series"
        root.mkdir()
        cls.work = Workspace(root)
        cls.config = RunConfig()
        save_json(root / "config.json", cls.config.model_dump())
        # Сдвиги общей плоской текстуры нужны только для входных пар.
        pixels = np.random.default_rng(17).integers(0, 256, (480, 640), dtype=np.uint8)
        inputs = []
        for i in range(3):
            image = Image.fromarray(np.roll(pixels, i * 8, axis=1))
            stream = BytesIO()
            image.save(stream, format="JPEG")
            stream.seek(0)
            inputs.append(PhotoInput(f"{i}.jpg", stream))
        _prepare_inputs(inputs, cls.work, cls.config)
        packet = json.loads((root / "img.json").read_text(encoding="utf8"))
        build_graph(root, packet, cls.config)
        packet["eligible"] = packet["components"][0]
        cls.packet = packet
        cls.work.publish("img", packet)
        validate_img(cls.work, packet, cls.config)

    def reject(self, packet):
        with (
            patch("app.reconstruction.sfm.map_scene") as native,
            patch.object(self.work, "stage") as stage,
            self.assertRaises(PipelineError) as error,
        ):
            reconstruct(self.work.root, packet, self.config, {}, work=self.work)
        stage.assert_not_called()
        self.assertEqual(error.exception.error["code"], "invalid_img")
        native.assert_not_called()

    def test_wrong_owner_missing_input_or_unknown_space(self):
        for change in (
            {"runId": "other"},
            {"passNumber": 2},
            {"database": "absent.db"},
            {"coordinate_space": "unknown"},
            {"eligible": ["p000001"]},
        ):
            with self.subTest(change=change):
                self.reject({**self.packet, **change})
        for change in (
            {"width": 639},
            {"scale_y": 0.8},
            {"orientation": 6},
            {"camera_id": 23},
            {"calibration": {"space": "wrong"}},
            {"sha256": "0" * 64},
        ):
            packet = copy.deepcopy(self.packet)
            packet["images"][0].update(change)
            self.reject(packet)
        packet = copy.deepcopy(self.packet)
        packet["pairs"][1]["images"][0] = "missing"
        self.reject(packet)
        frame = self.work.root / self.packet["images"][0]["working"]
        data = frame.read_bytes()
        try:
            frame.unlink()
            self.reject(self.packet)
        finally:
            frame.write_bytes(data)

    def test_malformed_blobs_and_missing_references_block_native_mapping(self):
        path = self.work.root / "database.db"
        original = path.read_bytes()
        for table, edit in (
            ("keypoints", "outside"),
            ("keypoints", "infinite"),
            ("descriptors", "short"),
            ("descriptors", "fewer"),
            ("matches", "missing"),
            ("two_view_geometries", "missing"),
        ):
            with self.subTest(table=table, edit=edit):
                db = sqlite3.connect(path)
                try:
                    row, blob = db.execute(
                        f"SELECT rowid,data FROM {table} LIMIT 1"
                    ).fetchone()
                    if table == "descriptors":
                        if edit == "short":
                            db.execute(
                                "UPDATE descriptors SET cols=127,data=substr(data,1,rows*127)"
                            )
                        else:
                            db.execute(
                                "UPDATE descriptors SET rows=rows-1,data=substr(data,1,(rows-1)*128)"
                            )
                    else:
                        if table == "keypoints":
                            value = np.float32(640 if edit == "outside" else np.inf)
                        else:
                            value = np.uint32(999999)
                        db.execute(
                            f"UPDATE {table} SET data=? WHERE rowid=?",
                            (value.tobytes() + blob[4:], row),
                        )
                    db.commit()
                    db.close()
                    # Пересчитываем хеш, чтобы проверить именно разбор повреждённых строк.
                    self.reject(
                        {
                            **self.packet,
                            "database_sha256": hashlib.sha256(
                                path.read_bytes()
                            ).hexdigest(),
                        }
                    )
                finally:
                    db.close()
                    path.write_bytes(original)

    def test_no_baseline_exhausts_unique_pairs_without_creating_cloud(self):
        stats = {}
        with self.assertRaises(PipelineError) as error:
            reconstruct(self.work.root, self.packet, self.config, stats)
        self.assertEqual(error.exception.error["code"], "triangulation_failed")
        self.assertIn("параллакс", error.exception.error["action"])
        pairs = [tuple(a["image_ids"]) for a in stats["initial_pairs"]]
        self.assertEqual(len(pairs), len(set(pairs)))
        self.assertEqual(len(pairs), 3)
        self.assertFalse((self.work.root / "cloud.ply").exists())
