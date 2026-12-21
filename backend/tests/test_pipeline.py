import json
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import pycolmap
from PIL import Image

from app.reconstruction.models import PhotoInput, PipelineError, RunConfig
from app.reconstruction.pipeline import run_sfm
from app.reconstruction.sfm import mapper_options, require_model


def jpeg(level):
    stream = BytesIO()
    Image.new("RGB", (640, 480), (level, 40, 80)).save(stream, format="JPEG")
    stream.seek(0)
    return PhotoInput(f"file-{level}.jpg", stream)


class PipelineTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_per_run_paths_and_invalid_inputs_stop_early(self):
        seen = set()
        for photos, expected in (
            ([jpeg(10), jpeg(20)], "too_few_images"),
            ([jpeg(10), jpeg(20), jpeg(10)], "duplicate_input"),
            ([jpeg(10), PhotoInput("bad.jpg", BytesIO(b"not jpeg"))], "invalid_jpeg"),
        ):
            result = run_sfm(photos, self.root)
            self.assertEqual(result["error"]["code"], expected)
            self.assertEqual(result["stage"], "preparation")
            folder = self.root / result["runId"]
            self.assertTrue((folder / "config.json").is_file())
            self.assertFalse((folder / "database.db").exists())
            self.assertFalse((folder / "cloud.ply").exists())
            self.assertNotIn(folder, seen)
            seen.add(folder)

    def test_featureless_jpegs_are_isolated_without_running_mapper(self):
        result = run_sfm([jpeg(10), jpeg(80), jpeg(130)], self.root)
        folder = self.root / result["runId"]
        self.assertEqual(result["error"]["code"], "insufficient_connectivity")
        self.assertEqual(result["stage"], "matching")
        self.assertEqual(len(result["isolated"]), 3)
        self.assertEqual(result["passNumber"], 1)
        self.assertFalse((folder / "pass-2").exists())
        self.assertEqual(len(result["unregistered"]), 3)
        self.assertEqual(result["stats"]["pairs"], 3)
        self.assertEqual((folder / "stage.txt").read_text(), "matching")
        self.assertFalse((folder / "cloud.ply").exists())

    def test_retry_boundary_and_stream_replay_from_originals(self):
        for side, expected in ((1600, 1), (1601, 2)):
            stream = BytesIO()
            Image.new("RGB", (side, 480), "black").save(stream, "JPEG")
            stream.seek(0)
            result = run_sfm(
                [jpeg(20), jpeg(50), PhotoInput("wide.jpg", stream)], self.root
            )
            self.assertEqual(result["passNumber"], expected)
            self.assertEqual(result["error"]["code"], "insufficient_connectivity")
            directory = self.root / result["runId"]
            self.assertEqual((directory / "pass-2").exists(), expected == 2)
            if expected == 2:
                packet = json.loads(
                    (directory / result["img"]).read_text(encoding="utf8")
                )
                self.assertEqual(packet["runId"], result["runId"])
                self.assertEqual(packet["images"][-1]["width"], 1601)
                self.assertEqual(packet["images"][0]["width"], 640)
                self.assertEqual(
                    (directory / "pass-2/originals/p000003.jpg").read_bytes(),
                    stream.getvalue(),
                )
                self.assertEqual(
                    json.loads((directory / "result.json").read_text(encoding="utf8")),
                    result,
                )

    def test_cli_returns_readable_json_on_failure(self):
        process = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-m",
                "app.sfm",
                str(self.root),
                "--work-dir",
                str(self.root / "runs"),
            ],
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(process.returncode, 1)
        result = json.loads(process.stdout)
        self.assertEqual(result["error"]["details"]["missing"], 3)
        self.assertTrue(Path(result["result"]).is_file())
        self.assertEqual(process.stderr, "")

    def test_missing_multiple_or_empty_scenes_are_not_success(self):
        empty = pycolmap.Reconstruction()
        for models, code in (
            ({}, "triangulation_failed"),
            ({1: empty, 2: empty}, "multiple_models"),
            ({1: empty}, "insufficient_reconstruction"),
        ):
            with self.assertRaises(PipelineError) as raised:
                require_model(models)
            self.assertEqual(raised.exception.error["code"], code)

    def test_real_colmap_options_receive_run_thresholds(self):
        config = RunConfig(
            min_inliers=23,
            min_angle_deg=2.5,
            reprojection_error_px=3.1,
            geometry_error_px=1.75,
        )
        options = mapper_options(config, ["file.png"])
        self.assertTrue(options.check())
        self.assertTrue(options.multiple_models)
        self.assertEqual(options.min_num_matches, 23)
        self.assertEqual(options.mapper.init_max_error, 1.75)
        self.assertEqual(options.mapper.filter_max_reproj_error, 3.1)
        self.assertEqual(options.mapper.filter_min_tri_angle, 2.5)
        self.assertEqual(options.triangulation.min_angle, 2.5)
        self.assertFalse(options.ba_use_gpu)
        self.assertFalse(options.triangulation.ignore_two_view_tracks)
        strict = mapper_options(RunConfig(use_two_view_tracks=False), ["a.jpg"])
        self.assertTrue(strict.triangulation.ignore_two_view_tracks)
