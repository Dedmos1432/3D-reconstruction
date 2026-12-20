import os
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from plyfile import PlyData, PlyElement

from app.reconstruction.depth import HEADER, DepthMap, check_depths
from app.reconstruction.full import MESSAGES, stage
from app.reconstruction.models import PipelineError
from app.reconstruction.openmvs import (
    MESH_ARGS,
    TEXTURE_ARGS,
    check_atlases,
    execute,
    find_tools,
)
from app.reconstruction.surface import filter_dense, observed_faces
from app.reconstruction.workspace import Workspace


def view(image_id=1, depth=1.0):
    return DepthMap(
        image_id,
        f"{image_id}.png",
        np.eye(3),
        np.eye(3),
        np.zeros(3),
        np.full((20, 20), depth, dtype=np.float32),
        0,
    )


class DepthTests(TestCase):
    def test_projection_requires_positive_finite_depth_and_one_percent(self):
        camera = view(depth=100)
        camera.depth[0, :6] = [101, 99, 101.01, 0, np.nan, np.inf]
        uv = np.array([[i, 0] for i in range(9)] + [[-1, 0], [20, 0], [0, 20]])
        z = np.full(len(uv), 100.0)
        z[6:9] = [0, -1, np.nan]
        self.assertEqual(camera.supported(uv, z).tolist(), [True, True] + [False] * 10)

    def test_backprojection_checks_another_camera_in_world_coordinates(self):
        a, b = view(), view(2, 0)
        a.center[:] = [3, 4, 5]
        b.center[:] = [4, 4, 5]
        b.depth[2, 1] = 1
        self.assertFalse(a.consistent_depth([a]).any())
        result = a.consistent_depth([a, b])
        self.assertEqual(np.argwhere(result).tolist(), [[2, 2]])
        self.assertEqual(result[2, 2], 1)

    def test_mask_preserves_original_depth_and_other_channels(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            registered = {1: "1.png", 2: "2.png"}
            for i, name in registered.items():
                path = root / f"depth{i:04d}.dmap"
                header = HEADER.pack(b"DR", 5, 0, 2, 1, 2, 1, 1, 2, len(name))
                camera = struct.pack("<II", 1, i) + np.eye(3).tobytes() * 2 + bytes(24)
                data = struct.pack("<4f", 1, i, 0.3, 0.4)
                path.write_bytes(header + name.encode() + camera + data)
            old = path.read_bytes()
            stats = {}
            maps = check_depths(root, registered, stats)
            self.assertEqual((root / "raw_depth" / path.name).read_bytes(), old)
            self.assertEqual(path.read_bytes()[-8:], old[-8:])
            for camera in maps:
                self.assertEqual(camera.depth.tolist(), [[1, 0]])
            path.write_bytes(old[:-1])
            with self.assertRaises(ValueError):
                DepthMap.read(path)

    def test_missing_or_inconsistent_maps_stop_before_fusion(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(PipelineError) as error:
                check_depths(root, {1: "1.png"}, {})
            self.assertEqual(error.exception.error["code"], "missing_depth_maps")
            for i in (1, 2):
                (root / f"depth{i}.dmap").write_bytes(bytes(1600))
            with (
                patch.object(DepthMap, "read", side_effect=[view(), view(2, 4)]),
                self.assertRaises(PipelineError) as error,
            ):
                check_depths(root, {1: "1.png", 2: "2.png"}, {})
            self.assertEqual(error.exception.error["code"], "inconsistent_depth")


class SurfaceTests(TestCase):
    def test_dense_cloud_requires_two_views_and_consistent_depths(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            vertices = np.array(
                [
                    (0, 0, 1, [1, 2]),
                    (0, 0, 1, [2, 2]),
                    (0, 0, 2, [1, 2]),
                    (0, 0, np.nan, [1, 2]),
                ],
                dtype=[
                    ("x", "f4"),
                    ("y", "f4"),
                    ("z", "f4"),
                    ("view_indices", "u4", (2,)),
                ],
            )
            PlyData([PlyElement.describe(vertices, "vertex")]).write(root / "fused.ply")
            stats = {}
            filter_dense(root, [view(), view(2)], stats)
            self.assertEqual(stats, {"fused_points": 4, "dense_points": 1})
            self.assertEqual(len(PlyData.read(root / "dense.ply")["vertex"]), 1)
            with self.assertRaises(PipelineError) as error:
                filter_dense(root, [view(), view(2, 4)], {})
            self.assertEqual(error.exception.error["code"], "empty_dense_cloud")

    def test_rejects_unconfirmed_centers_long_edges_and_hidden_triangles(self):
        for args in (MESH_ARGS, TEXTURE_ARGS):
            self.assertEqual(args[args.index("--close-holes") + 1], 0)
        triangles = np.array(
            [
                [[1, 1, 1], [7, 1, 1], [1, 7, 1]],
                [[1, 1, 1], [15, 1, 1], [1, 7, 1]],
                [[1, 1, -1], [2, 1, -1], [1, 2, -1]],
            ],
            dtype=float,
        )
        camera = view()
        self.assertEqual(
            observed_faces(triangles, [camera]).tolist(), [True, False, False]
        )
        camera.depth[3, 3] = 0
        self.assertFalse(observed_faces(triangles, [camera]).any())


class ToolTests(TestCase):
    def test_explicit_installation_path_does_not_silently_fall_back(self):
        with (
            TemporaryDirectory() as tmp,
            patch.dict(os.environ, OPENMVS_BIN=tmp),
            self.assertRaises(PipelineError) as error,
        ):
            find_tools()
        self.assertEqual(error.exception.error["code"], "openmvs_missing")

    def test_missing_atlas_stops_texturing(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "textured.mtl").write_text("map_Kd a.jpg\nmap_Kd b.jpg\n")
            (root / "a.jpg").write_bytes(b"one")
            with self.assertRaises(PipelineError) as error:
                check_atlases(root)
            self.assertEqual(error.exception.error["code"], "missing_texture")

    def test_exit_zero_without_output_and_nonzero_with_output_both_fail(self):
        with TemporaryDirectory() as tmp, patch("subprocess.run") as run:
            root = Path(tmp)
            for status, name in [(0, "mesh"), (1, "texturing")]:
                run.return_value.returncode = status
                if status:
                    (root / "out").write_bytes(b"partial")
                with (
                    self.assertRaises(PipelineError) as error,
                    stage(Workspace(root), name),
                ):
                    execute("tool", root, [], ["out"])
                self.assertEqual(error.exception.error["code"], name + "_failed")
                self.assertEqual(error.exception.error["message"], MESSAGES[name])
                self.assertFalse((root / "model.glb").exists())
