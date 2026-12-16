"""Перенос материалов и текстурных координат OpenMVS из OBJ в glTF 2.0."""

from pathlib import Path

import numpy as np
import trimesh

from .models import PipelineError
from .surface import textured_triangles, valid_triangles


def to_gltf(camera: dict) -> np.ndarray:
    # Базис первой камеры: X вправо, Y вверх, видимая сцена вдоль -Z.
    # Один жёсткий поворот и перенос для всей сцены, без масштабирования.
    transform = np.eye(4)
    transform[:3, :3] = np.diag([1, -1, -1]) @ np.asarray(camera["R"])
    transform[:3, 3] = -transform[:3, :3] @ np.asarray(camera["center"])
    return transform


def pack_obj(obj: Path, target: Path, camera: dict, stats: dict) -> None:
    transform = to_gltf(camera)
    source = trimesh.load_scene(obj, process=False, group_material=True)
    scene = trimesh.Scene()
    scene.metadata["scale"] = "relative"
    total = 0
    for name, part in source.geometry.items():
        material = part.visual.material
        if material.image is None:
            raise ValueError("Не найден атлас материала.")
        material.image.load()
        uv = np.asarray(part.visual.uv, dtype=np.float32)
        xyz = (part.vertices @ transform[:3, :3].T + transform[:3, 3]).astype(
            np.float32
        )
        faces = np.asarray(part.faces)
        valid = valid_triangles(xyz, faces)
        if uv.shape != (len(xyz), 2) or not np.isfinite(uv).all():
            raise ValueError("Текстурные координаты повреждены.")
        valid &= textured_triangles(uv, faces)
        if not valid.any():
            continue
        used, indices = np.unique(faces[valid], return_inverse=True)
        pbr = trimesh.visual.material.PBRMaterial(
            name=material.name,
            baseColorTexture=material.image,
            baseColorFactor=material.diffuse,
            metallicFactor=0.0,
            roughnessFactor=1.0,
        )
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
    target.write_bytes(trimesh.exchange.gltf.export_glb(scene, include_normals=False))
