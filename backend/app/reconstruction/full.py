"""Завершение M5 и M6 после успешного SfM."""

from contextlib import contextmanager
from pathlib import Path

import pycolmap

from .calibration import to_working
from .depth import check_depths, fingerprints
from .export import pack_obj
from .glb import validate_glb
from .mesh_check import check_surface
from .models import PipelineError
from .openmvs import (
    MESH_ARGS,
    TEXTURE_ARGS,
    check_atlases,
    densify_args,
    execute,
    find_tools,
    undistort,
)
from .surface import filter_dense, filter_mesh, read_mesh
from .workspace import Workspace

MESSAGES = {
    "undistortion": "Не удалось скорректировать искажения зарегистрированных снимков.",
    "conversion": "Не удалось передать камеры и снимки из COLMAP в OpenMVS.",
    "depth": "Не удалось построить карты глубины.",
    "consistency": "Не удалось проверить согласованность карт глубины.",
    "fusion": "Не удалось объединить карты глубины.",
    "filtering": "Не удалось получить достоверное плотное облако.",
    "mesh": "Не удалось построить подтверждённую поверхность.",
    "mesh_verification": "Не удалось сверить поверхность с наблюдениями камер.",
    "texturing": "Не удалось назначить текстуры по зарегистрированным снимкам.",
    "packaging": "Не удалось упаковать сетку и текстуры в GLB.",
    "validation": "Не удалось проверить сохранённый GLB.",
}


@contextmanager
def stage(work: Workspace, name: str):
    work.stage(name)
    try:
        yield
    except PipelineError as exc:
        if exc.error["code"] != "openmvs_failed":
            raise
        raise PipelineError(
            f"{name}_failed",
            MESSAGES[name],
            exc.error["action"],
            **exc.error["details"],
        ) from exc
    except OSError as exc:
        raise PipelineError(
            "storage_error",
            MESSAGES[name],
            "Проверьте свободное место и права на чтение и запись.",
        ) from exc
    except Exception as exc:
        raise PipelineError(
            f"{name}_failed",
            MESSAGES[name],
            "Проверьте файлы запуска, свободное место и качество исходных кадров.",
        ) from exc


def geometry_packet(root, packet, sparse, maps):
    corrected = pycolmap.Reconstruction(root / "mvs/undistorted/sparse")
    sources = {im["image_id"]: im for im in packet["images"]}
    cameras = {c["image_id"]: c for c in sparse["cameras"]}
    frames = []
    for depth in maps:
        src = sources[depth.image_id]
        frame = corrected.image(depth.image_id)
        frames.append(
            {
                "id": src["id"],
                "photo_id": src["photo_id"],
                "image_id": depth.image_id,
                "original": src["original"],
                "sha256": src["sha256"],
                "original_size": src["original_size"],
                "orientation": src["orientation"],
                "oriented_size": src["oriented_size"],
                "working": src["working"],
                "original_to_working": to_working(src, "original").tolist(),
                "oriented_to_working": to_working(src, "oriented").tolist(),
                "camera": cameras[depth.image_id],
                "undistorted": {
                    "image": f"mvs/undistorted/images/{frame.name}",
                    "size": [frame.camera.width, frame.camera.height],
                    "model": frame.camera.model_name,
                    "K": frame.camera.calibration_matrix().tolist(),
                },
                "depth": {
                    "file": f"mvs/{depth.filename}",
                    "size": list(depth.depth.shape[::-1]),
                    "K": depth.k.tolist(),
                    "R": depth.rotation.tolist(),
                    "center": depth.center.tolist(),
                    "pixel_center": [0, 0],
                },
            }
        )
    return {
        "img": "img.json",
        "sfm": "sfm.json",
        "dense": "mvs/dense.ply",
        "cloud": sparse["cloud"],
        "sparse": sparse["sparse"],
        "sparse_observations": "sfm.json",
        "dense_observations": "mvs/observations.npy",
        "registered": sparse["registered"],
        "frames": frames,
        "originals": {im["id"]: im["original"] for im in frames},
    }


def finish_model(
    root: Path,
    packet: dict,
    sparse: dict,
    stats: dict,
    *,
    work: Workspace | None = None,
) -> dict:
    # Координатор публикует GEO только после проверки плотного облака.
    workspace = work or Workspace(root)
    tools, maps = build_dense(workspace, packet, stats)
    if work is not None:
        work.publish("geo", geometry_packet(root, packet, sparse, maps))
        sparse = work.load_scene()
    return build_surface(workspace, tools, maps, sparse, stats)


def build_dense(work, packet, stats):
    root = work.root
    directory = root / "mvs"
    with stage(work, "undistortion"):
        tools = find_tools()
        registered = undistort(root, packet)
        stats["undistorted_images"] = len(registered)
    with stage(work, "conversion"):
        execute(
            tools["InterfaceCOLMAP"],
            directory,
            ["-i", "undistorted", "-o", "scene.mvs"],
            ["scene.mvs"],
        )
    with stage(work, "depth"):
        execute(
            tools["DensifyPointCloud"],
            directory,
            densify_args(estimation=True),
            ["depth_pass.mvs"],
        )
    with stage(work, "consistency"):
        corrected = pycolmap.Reconstruction(directory / "undistorted/sparse")
        maps = check_depths(directory, registered, stats, corrected=corrected)
        checksums = fingerprints(directory)
    with stage(work, "fusion"):
        execute(
            tools["DensifyPointCloud"],
            directory,
            densify_args(estimation=False),
            ["fused.mvs", "fused.ply"],
        )
        if checksums != fingerprints(directory):
            raise ValueError("При объединении карты глубины изменились.")
    with stage(work, "filtering"):
        filter_dense(directory, maps, stats)
    return tools, maps


def build_surface(work, tools, maps, sparse, stats):
    root = work.root
    directory = root / "mvs"
    with stage(work, "mesh"):
        execute(tools["ReconstructMesh"], directory, MESH_ARGS, ["raw_mesh.ply"])
        filter_mesh(directory, maps, stats)
    with stage(work, "mesh_verification"):
        # Читаем именно файл, который далее получит TextureMesh.
        _, vertices, faces = read_mesh(directory / "mesh.ply")
        check_surface(vertices, faces, sparse, stats)
    with stage(work, "texturing"):
        execute(
            tools["TextureMesh"],
            directory,
            TEXTURE_ARGS,
            ["textured.obj", "textured.mtl"],
        )
        check_atlases(directory)
    return save_model(work, sparse, stats)


def save_model(work, sparse, stats):
    root = work.root
    directory = root / "mvs"
    candidate = root / "model.pending"
    with stage(work, "packaging"):
        pack_obj(directory / "textured.obj", candidate, sparse["cameras"][0], stats)
    with stage(work, "validation"):
        stats["glb"] = validate_glb(candidate)
        if stats["glb"]["triangles"] != stats["textured_faces"]:
            raise ValueError("Не совпало количество граней.")
        candidate.replace(root / "model.glb")
    return {
        "model": "model.glb",
        "scale": "relative",
        "dense": "mvs/dense.ply",
        "mesh": "mvs/mesh.ply",
        "sfm": "sfm.json",
        "registered": sparse["registered"],
    }
