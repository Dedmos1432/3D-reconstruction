from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np
from PIL import Image
from pydantic import ValidationError

from app.reconstruction.feature_extraction import extract
from app.reconstruction.geometry_verification import (
    components,
    require_scene,
    symmetric_errors,
    verify,
)
from app.reconstruction.matching import match
from app.reconstruction.models import PhotoInput, PipelineError, RunConfig
from app.reconstruction.preprocessing import prepare


class ImageTests(TestCase):
    def test_exif_and_resize_change_only_working_copy(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("originals", "images", "thumbnails"):
                (root / name).mkdir()
            exif = Image.Exif()
            exif[274] = 6
            exif[41989] = 36
            image = Image.new("RGB", (1600, 800), "red")
            image.paste("blue", box=(800, 0, 1600, 800))
            stream = BytesIO()
            image.save(stream, format="JPEG", exif=exif)
            data = stream.getvalue()
            photo = PhotoInput("../outside.jpg", BytesIO(data))
            cfg = RunConfig(max_image_size=800)
            row = prepare(photo, "p1", root, cfg)
            self.assertEqual((root / row["original"]).read_bytes(), data)
            self.assertEqual(row["original_size"], [1600, 800])
            self.assertEqual(row["orientation"], 6)
            self.assertEqual(row["initial_focal_px"], 800)
            with Image.open(root / row["working"]) as working:
                self.assertEqual(working.size, (400, 800))
                self.assertNotIn(274, working.getexif())
                self.assertGreater(working.getpixel((40, 30))[0], 240)
                self.assertGreater(working.getpixel((40, 700))[2], 240)
            with Image.open(root / row["thumbnail"]) as preview:
                self.assertEqual(preview.size, (192, 384))

    def test_sift_coordinates_and_common_descriptor_format(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "grid.png"
            grid = Image.new("L", (320, 320), 255)
            for i in range(20, 300, 40):
                for j in range(20, 300, 40):
                    grid.paste(0, (i, j, i + 16, j + 16))
            grid.save(path)
            features = extract(path, RunConfig())
            self.assertGreater(len(features.xy), 15)
            self.assertTrue(np.all((features.xy >= 0) & (features.xy < 320)))
            self.assertEqual(features.descriptors.shape, (len(features.xy), 128))

    def test_ratio_is_strict_requires_two_neighbors_and_positive_second(self):
        first = np.zeros((1, 1), np.float32)
        for neighbors in ([], [1], [0, 0], [4, 5], [5, 6]):
            second = np.array(neighbors, np.float32).reshape(-1, 1)
            self.assertEqual(match(first, second, 0.8).shape, (0, 2))
        second = np.array([[3], [2]], np.float32)
        self.assertEqual(match(first, second, 0.8).tolist(), [[0, 1]])

    def test_epipolar_threshold_must_hold_on_both_sides(self):
        f = np.array([[0, 0, 0], [0, 0, -1], [0, 2, 0]], float)
        a = np.array([[3, 2], [3, 2], [3, 2]])
        b = np.array([[7, 4], [7, 6], [7, 7]])
        # Для третьего совпадения одна дистанция 1,5, другая 3.
        for errors in (symmetric_errors(f, a, b), symmetric_errors(f.T, b, a)):
            np.testing.assert_allclose(errors, [0, 2, 3])
        self.assertTrue(np.isinf(symmetric_errors(f * 0, a, b)).all())
        matrix, valid = verify(a, b, np.array([[0, 0]], np.uint32), RunConfig())
        self.assertIsNone(matrix)
        self.assertEqual(len(valid), 0)

    def test_only_one_nontrivial_component_with_three_views_passes(self):
        images = [{"id": i, "name": f"frame{i}"} for i in range(6)]
        isolated, groups = components(range(6), [(1, 2), (2, 0)])
        self.assertEqual(isolated, [3, 4, 5])
        self.assertEqual(require_scene(images, groups), [0, 1, 2])
        for edges in ([], [(1, 2)], [(1, 2), (2, 3), (4, 5)]):
            _, groups = components(range(6), edges)
            with self.assertRaises(PipelineError) as raised:
                require_scene(images, groups)
            error = raised.exception.error
            self.assertEqual(error["code"], "insufficient_connectivity")
            for group in groups:
                for vertex in group:
                    self.assertIn(f"frame{vertex}", error["message"])

    def test_config_is_frozen_and_finite(self):
        config = RunConfig()
        with self.assertRaises(ValidationError):
            config.ratio = 0.99
        for change in (
            {"ratio": 1.0},
            {"geometry_error_px": float("nan")},
            {"min_angle_deg": 0},
            {"bad_key": True},
        ):
            with self.assertRaises(ValidationError):
                RunConfig(**change)
