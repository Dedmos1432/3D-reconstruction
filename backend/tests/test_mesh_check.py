"""Контрольные лучи и треугольники только для проверки REC_004."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from plyfile import PlyData, PlyElement

from app.reconstruction.depth import DepthMap
from app.reconstruction.full import build_surface
from app.reconstruction.mesh_check import (
    View,
    check_surface,
    compare_surface,
    widest_pair,
)
from app.reconstruction.models import PipelineError
from app.reconstruction.raycast import RayIndex
from app.reconstruction.surface import read_mesh
from app.reconstruction.workspace import Workspace

PLANE = np.array([[-1.0, -1.0, 5.0], [1.0, -1.0, 5.0], [0.0, 1.0, 5.0]])
FACE = np.array([[0, 1, 2]])


def camera(image_id, x):
    return {
        "model": "SIMPLE_RADIAL",
        "width": 100,
        "height": 100,
        "params": [100.0, 50.0, 50.0, 0.0],
        "center": [x, 0, 0],
        "R": np.eye(3),
        "photo_id": f"p{image_id:06d}",
        "image_id": image_id,
    }


def scene(total, inside):
    cameras = [camera(1, 0), camera(2, 1)]
    points = []
    for i in range(total):
        x = (0.0 if i < inside else 1.5) + i / 100
        points.append(
            {
                "xyz": [x, 0.0, 5.0],
                "observations": [
                    {
                        "image_id": c["image_id"],
                        "photo_id": c["photo_id"],
                        "xy": [50 + 20 * (x - c["center"][0]), 50.0],
                    }
                    for c in reversed(cameras)
                ],
            }
        )
    return {
        "cameras": cameras,
        "points": points,
        "registered": [c["photo_id"] for c in cameras],
    }


def write_ply(path, xyz, faces):
    vertex = np.empty(len(xyz), dtype=[(name, "<f4") for name in "xyz"])
    for i, name in enumerate("xyz"):
        vertex[name] = xyz[:, i]
    triangles = np.empty(len(faces), dtype=[("vertex_indices", "<i4", (3,))])
    triangles["vertex_indices"] = faces
    PlyData(
        [PlyElement.describe(vertex, "vertex"), PlyElement.describe(triangles, "face")]
    ).write(path)


class MeshTests(TestCase):
    def test_invalid_mesh_and_unreferenced_nonfinite_vertex(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "mesh.ply"
            for xyz, faces in (
                (PLANE, FACE[:0]),
                (PLANE[:2], FACE),
                (PLANE, [[-1, 1, 2]]),
                (PLANE, [[0, 1, 3]]),
                (PLANE, [[0, 1, 1]]),
                (PLANE * [1, 0, 1], FACE),
                (np.vstack((PLANE, [np.inf, 0, 0])), FACE),
            ):
                with self.subTest(faces=faces):
                    write_ply(path, xyz, faces)
                    with self.assertRaises(ValueError):
                        read_mesh(path)

    def test_thresholds_misses_and_too_few_points(self):
        for m, k, reason in (
            (0, 0, "too_few_points"),
            (14, 14, "too_few_points"),
            (20, 15, "mesh_mismatch"),
            (20, 16, "consistent"),
            (15, 12, "consistent"),
        ):
            with self.subTest(m=m, k=k):
                sparse = scene(m, k)
                # Одно наблюдение не образует пары и не входит в m.
                sparse["points"].append({"observations": [{}]})
                stats = {}
                if reason == "consistent":
                    check_surface(PLANE, FACE, sparse, stats)
                else:
                    with self.assertRaises(PipelineError) as error:
                        check_surface(PLANE, FACE, sparse, stats)
                    details = error.exception.error["details"]
                    self.assertEqual((details["m"], details["k"]), (m, k))
                    self.assertEqual(details["photo_ids"], sparse["registered"])
                report = stats["mesh_check"]
                self.assertEqual(
                    (report["m"], report["k"], report["missed"], report["reason"]),
                    (m, k, m - k, reason),
                )

    def test_first_hit_shift_and_occlusion(self):
        sparse = scene(20, 20)
        # Сдвиг по Z меняет проекцию, хотя все точки SfM остались прежними.
        far = PLANE + [0, 0, 5]
        self.assertEqual(compare_surface(far, FACE, sparse)["reprojection"], 20)
        two = np.array([[0, 1, 2], [5, 4, 3]])
        self.assertEqual(compare_surface(np.vstack((far, PLANE)), two, sparse)["k"], 20)
        # Узкое препятствие закрывает точку только со второй позиции.
        blocker = PLANE * 0.15 + [0.55, 0, 1.75]
        result = compare_surface(np.vstack((PLANE, blocker)), two, sparse)
        self.assertEqual(result["occluded"], 20)
        self.assertEqual(result["k"], 0)
        self.assertEqual(compare_surface(PLANE + [4, 0, 0], FACE, sparse)["missed"], 20)

    def test_reference_measurement_not_xyz_and_pixel_threshold(self):
        sparse = scene(1, 1)
        target, reference = sparse["points"][0]["observations"]
        reference["xy"][0] += 3
        target["xy"][0] += 7
        self.assertEqual(compare_surface(PLANE, FACE, sparse)["k"], 1)
        target["xy"][0] += 0.001
        self.assertEqual(compare_surface(PLANE, FACE, sparse)["reprojection"], 1)
        sparse["cameras"][1]["center"] = [-2.35, 0, 0]
        self.assertEqual(compare_surface(PLANE, FACE, sparse)["outside"], 1)

    def test_widest_pair_lower_id_rotation_and_radial_distortion(self):
        cameras = [camera(10, 1), camera(3, 0.4), camera(2, 0)]
        cameras[0]["R"] = [[0, -1, 0], [1, 0, 0], [0, 0, 1]]
        cameras[0]["params"][-1] = 0.5
        cameras[2]["params"][-1] = 0.3
        views = {c["image_id"]: View(c) for c in cameras}
        # Проекция (0.25, 0, 5) в нормированных координатах (0.05,0) и (0,-0.15).
        coords = [
            [50, 50 - 15 * (1 + 0.5 * 0.15**2)],
            [47, 50],
            [50 + 5 * (1 + 0.3 * 0.05**2), 50],
        ]
        point = {
            "xyz": [0.25, 0.0, 5.0],
            "observations": [
                {"image_id": c["image_id"], "photo_id": c["photo_id"], "xy": xy}
                for c, xy in zip(cameras, coords, strict=True)
            ],
        }
        first, second = widest_pair(point, views)
        self.assertEqual((first["image_id"], second["image_id"]), (2, 10))
        np.testing.assert_allclose(views[2].ray(first["xy"]), [0.05, 0, 1], atol=1e-9)
        np.testing.assert_allclose(
            views[10].project(np.array(point["xyz"])), second["xy"]
        )
        self.assertEqual(
            compare_surface(PLANE, FACE, {"cameras": cameras, "points": [point]})["k"],
            1,
        )

    def test_index_finds_nearest_across_nodes_and_ray_batches(self):
        xyz = np.vstack([PLANE + [0, 0, i] for i in range(32, -1, -1)])
        index = RayIndex(xyz, np.arange(len(xyz)).reshape(-1, 3))
        origins = np.zeros((1050, 3))
        origins[-1, 0] = 3
        directions = np.tile([0.0, 0.0, 2.0], (len(origins), 1))
        directions[-2, 2] = -1
        distances = index.first_hit(origins, directions)
        np.testing.assert_allclose(distances[:-2], 2.5)
        self.assertTrue(np.isinf(distances[-2:]).all())

    def test_failed_check_stops_before_texture_and_model(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = root / "mvs"
            directory.mkdir()
            write_ply(directory / "raw_mesh.ply", PLANE, FACE)
            depth = DepthMap(
                1,
                "view.png",
                np.array([[10, 0, 10], [0, 10, 10], [0, 0, 1]]),
                np.eye(3),
                np.zeros(3),
                np.full((20, 20), 5.0),
                0,
            )
            stats = {}
            tools = {"ReconstructMesh": "mesh", "TextureMesh": "texture"}
            with (
                patch("app.reconstruction.full.execute") as execute,
                self.assertRaises(PipelineError) as error,
            ):
                build_surface(Workspace(root), tools, [depth], scene(20, 15), stats)
            execute.assert_called_once()
            self.assertEqual(execute.call_args.args[0], "mesh")
            self.assertEqual(error.exception.error["code"], "mesh_verification_failed")
            self.assertEqual(stats["mesh_check"]["reason"], "mesh_mismatch")
            self.assertEqual((root / "stage.txt").read_text(), "mesh_verification")
            self.assertFalse((root / "model.glb").exists())
            self.assertFalse((directory / "textured.obj").exists())
