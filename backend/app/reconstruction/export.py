"""Перенос материалов и текстурных координат OpenMVS из OBJ в glTF 2.0."""

import errno
import os
import shutil
from math import ceil, sqrt
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image

from .glb import MAX_ATLAS_SIDE, check_atlas_size, check_size
from .models import PipelineError
from .surface import textured_triangles, valid_triangles


def to_gltf(camera: dict) -> np.ndarray:
    # Базис первой камеры: X вправо, Y вверх, видимая сцена вдоль -Z.
    # Один жёсткий поворот и перенос для всей сцены, без масштабирования.
    transform = np.eye(4)
    transform[:3, :3] = np.diag([1, -1, -1]) @ np.asarray(camera["R"])
    transform[:3, 3] = -transform[:3, :3] @ np.asarray(camera["center"])
    return transform


def single_atlas(parts):
    """OpenMVS может разбить развёртку на несколько карт даже с max-texture-size."""
    if len(parts) == 1:
        material = parts[0].visual.material
        check_atlas_size(*material.image.size)
        return material.image, material.diffuse

    columns = ceil(sqrt(len(parts)))
    rows = ceil(len(parts) / columns)
    gutter = 2
    side = min(
        MAX_ATLAS_SIDE // columns,
        max(max(p.visual.material.image.size) for p in parts) + 2 * gutter,
    )
    if side <= 2 * gutter:
        raise ValueError("Недостаточно места для текстур.")
    width, height = columns * side, rows * side
    atlas = Image.new("RGB", (width, height))
    for index, part in enumerate(parts):
        material = part.visual.material
        check_atlas_size(*material.image.size)
        image = material.image.convert("RGB")
        image.thumbnail(
            (side - 2 * gutter, side - 2 * gutter), Image.Resampling.LANCZOS
        )
        # Сохраняем цвет материала и защищаем границы от смешения соседних карт.
        rgb = np.asarray(image, dtype=np.uint16) * material.diffuse[:3].astype(
            np.uint16
        )
        tile = np.pad(
            ((rgb + 127) // 255).astype(np.uint8),
            ((gutter, gutter), (gutter, gutter), (0, 0)),
            mode="edge",
        )
        x, y = index % columns * side, index // columns * side
        atlas.paste(Image.fromarray(tile), (x, y))
        # В OBJ начало V внизу, а у изображения начало Y вверху.
        uv = part.visual.uv
        uv[:, 0] = (x + gutter + uv[:, 0] * image.width) / width
        uv[:, 1] = 1 - (y + gutter + (1 - uv[:, 1]) * image.height) / height
    return atlas, [255, 255, 255, 255]


def pack_obj(obj: Path, target: Path, camera: dict, stats: dict) -> None:
    transform = to_gltf(camera)
    source = trimesh.load_scene(obj, process=False, group_material=True)
    scene = trimesh.Scene()
    scene.metadata["scale"] = "relative"
    total = 0
    parts = list(source.geometry.values())
    if not parts:
        raise ValueError("Пустая поверхность.")
    for part in parts:
        if part.visual.material.image is None:
            raise ValueError("Не найден атлас материала.")
        uv = np.asarray(part.visual.uv)
        if uv.shape != (len(part.vertices), 2) or not ((0 <= uv) & (uv <= 1)).all():
            raise PipelineError(
                "invalid_uv",
                "Координаты текстуры должны находиться в диапазоне от 0 до 1.",
                "Проверьте исходные снимки и повторите построение.",
            )
    atlas, color = single_atlas(parts)
    stats.update(source_atlases=len(parts), atlas_size=list(atlas.size))
    pbr = trimesh.visual.material.PBRMaterial(
        name="atlas",
        baseColorTexture=atlas,
        baseColorFactor=color,
        metallicFactor=0.0,
        roughnessFactor=1.0,
    )
    for name, part in source.geometry.items():
        uv = np.asarray(part.visual.uv, dtype=np.float32)
        xyz = (part.vertices @ transform[:3, :3].T + transform[:3, 3]).astype(
            np.float32
        )
        faces = np.asarray(part.faces)
        valid = valid_triangles(xyz, faces)
        valid &= textured_triangles(uv, faces)
        if not valid.any():
            continue
        used, indices = np.unique(faces[valid], return_inverse=True)
        geometry = trimesh.Trimesh(
            vertices=xyz[used],
            faces=indices.reshape(-1, 3),
            visual=trimesh.visual.TextureVisuals(uv=uv[used], material=pbr),
            process=False,
        )
        scene.add_geometry(geometry, geom_name=name)
        total += len(geometry.faces)
    if not total:
        raise PipelineError(
            "no_textured_faces",
            "Не удалось назначить текстуру ни одной грани.",
            "Добавьте чёткие снимки поверхности с перекрытием.",
        )
    stats.update(textured_faces=total, world_to_gltf=transform.tolist())
    data = trimesh.exchange.gltf.export_glb(scene, include_normals=False)
    check_size(len(data))
    if shutil.disk_usage(target.parent).free < len(data):
        raise OSError(errno.ENOSPC, "Недостаточно места для модели.")
    with target.open("wb") as output:
        if output.write(data) != len(data):
            raise OSError("Неполная запись модели.")
        output.flush()
        os.fsync(output.fileno())
