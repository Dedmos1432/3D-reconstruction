"""Дополнительный контроль видимости после слияния и выделения поверхности."""

from pathlib import Path

import numpy as np
from plyfile import PlyData, PlyElement

from .depth import BATCH, DepthMap
from .models import PipelineError


def coordinates(rows) -> np.ndarray:
    return np.column_stack([rows[key] for key in ("x", "y", "z")])


def filter_dense(directory: Path, maps: list[DepthMap], stats: dict) -> None:
    cloud = PlyData.read(directory / "fused.ply", mmap=False)
    rows = cloud["vertex"].data
    xyz = coordinates(rows)
    keep = np.isfinite(xyz).all(axis=1)
    # Сохраняем списки камер и весов: ReconstructMesh использует их при построении.
    keep &= np.fromiter(
        (len(set(views)) >= 2 for views in rows["view_indices"]),
        dtype=bool,
        count=len(rows),
    )
    observations = []
    accepted = 0
    for start in range(0, len(rows), BATCH):
        block = slice(start, start + BATCH)
        points = xyz[block]
        support = np.zeros(len(points), dtype=np.int32)
        visible = []
        for view in maps:
            uv, z = view.project(points)
            mask = view.supported(uv, z)
            support += mask
            visible.append(mask)
        keep[block] &= support >= 2
        # Индекс в dense.ply присваивается после отсева. Индексы камер PLY
        # OpenMVS и зарегистрированные image_id COLMAP могут различаться.
        dense_ids = accepted + np.cumsum(keep[block]) - 1
        accepted += int(keep[block].sum())
        for view, mask in zip(maps, visible, strict=True):
            seen = mask & keep[block]
            if not seen.any():
                continue
            uv, z = view.project(points[seen])
            x, y = (uv + 0.5).astype(np.int32).T
            records = np.empty(
                len(z),
                dtype=[
                    ("point_index", "<u4"),
                    ("image_id", "<u4"),
                    ("x", "<u4"),
                    ("y", "<u4"),
                    ("z_projected", "<f8"),
                    ("z_map", "<f4"),
                ],
            )
            records["point_index"] = dense_ids[seen]
            records["image_id"] = view.image_id
            records["x"], records["y"] = x, y
            records["z_projected"], records["z_map"] = z, view.depth[y, x]
            observations.append(records)
    stats.update(fused_points=len(rows), dense_points=int(keep.sum()))
    if not keep.any():
        raise PipelineError(
            "empty_dense_cloud",
            "Нет достоверных точек плотного облака.",
            "Увеличьте перекрытие соседних кадров и смените точки съёмки.",
        )
    cloud["vertex"].data = rows[keep]
    cloud.write(directory / "dense.ply")
    np.save(
        directory / "observations.npy", np.concatenate(observations), allow_pickle=False
    )


def valid_triangles(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    if faces.dtype.kind not in "iu" or faces.ndim != 2 or faces.shape[1] != 3:
        raise ValueError("Грани должны быть треугольными.")
    if (faces < 0).any() or (faces >= len(vertices)).any():
        raise ValueError("Индекс за пределами массива вершин.")
    a, b, c = vertices[faces].astype(np.float64).transpose(1, 0, 2)
    cross = np.cross(b - a, c - a)
    return np.isfinite(cross).all(axis=1) & (cross != 0).any(axis=1)


def textured_triangles(uv: np.ndarray, faces: np.ndarray) -> np.ndarray:
    # Для граней без назначения снимка OpenMVS сводит UV в одну точку.
    a, b, c = uv[faces].astype(np.float64).transpose(1, 0, 2)
    u, v = b - a, c - a
    return np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]) > 0


def observed_faces(triangles: np.ndarray, maps: list[DepthMap]) -> np.ndarray:
    """Отсекает длинные мосты графового разреза и грани вне карт видимости."""
    keep = np.zeros(len(triangles), bool)
    for view in maps:
        pending = np.flatnonzero(~keep)
        if not len(pending):
            break
        xyz = triangles[pending]
        # В одной камере проверяем вершины, середины рёбер и центр грани.
        samples = np.concatenate(
            (xyz, (xyz + np.roll(xyz, 1, axis=1)) / 2, xyz.mean(axis=1, keepdims=True)),
            axis=1,
        )
        uv, depth = view.project(samples.reshape(-1, 3))
        supported = view.supported(uv, depth).reshape(-1, 7).all(axis=1)
        pixels = uv.reshape(-1, 7, 2)[:, :3]
        edges = pixels - np.roll(pixels, 1, axis=1)
        # Ограничиваем шаг между проверяемыми участками в проекции.
        short = (np.sum(edges**2, axis=2) <= 12**2).all(axis=1)
        keep[pending] = supported & short
    return keep


def read_mesh(path: Path):
    """Проверяем в том числе неиспользуемые вершины и длину каждой записи PLY."""
    mesh = PlyData.read(path, known_list_len={"face": {"vertex_indices": 3}})
    vertex = mesh["vertex"].data
    faces = mesh["face"]["vertex_indices"]
    if len(vertex) < 3 or len(faces) == 0:
        raise ValueError("Пустая полигональная сетка.")
    if faces.dtype.kind == "O":
        faces = np.stack(faces)
    xyz = coordinates(vertex)
    if not np.isfinite(xyz).all() or not valid_triangles(xyz, faces).all():
        raise ValueError("Некорректная вершина или вырожденная грань.")
    return vertex, xyz, faces


def filter_mesh(directory: Path, maps: list[DepthMap], stats: dict) -> None:
    vertex, xyz, faces = read_mesh(directory / "raw_mesh.ply")
    keep = np.zeros(len(faces), dtype=bool)
    for start in range(0, len(faces), 8192):
        block = slice(start, start + 8192)
        keep[block] = observed_faces(xyz[faces[block]], maps)
    if not keep.any():
        raise PipelineError(
            "empty_mesh",
            "Нет допустимых граней, подтверждённых картами глубины.",
            "Снимите проблемные участки с дополнительных точек.",
        )
    used, indices = np.unique(faces[keep], return_inverse=True)
    triangles = np.empty(int(keep.sum()), dtype=[("vertex_indices", "<u4", (3,))])
    triangles["vertex_indices"] = indices.reshape(-1, 3)
    output = PlyData(
        [
            PlyElement.describe(vertex[used], "vertex"),
            PlyElement.describe(triangles, "face", val_types={"vertex_indices": "u4"}),
        ],
        byte_order="<",
    )
    output.write(directory / "mesh.ply")
    stats.update(raw_faces=len(faces), observed_faces=len(triangles))
