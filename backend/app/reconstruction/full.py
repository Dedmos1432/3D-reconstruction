"""Завершение M5 и M6 после успешного SfM."""

from contextlib import contextmanager
from pathlib import Path

from .depth import check_depths, fingerprints
from .export import pack_obj
from .glb import validate_glb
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
from .surface import filter_dense, filter_mesh

MESSAGES = {
    "undistortion": "Не удалось скорректировать искажения зарегистрированных снимков.",
    "conversion": "Не удалось передать камеры и снимки из COLMAP в OpenMVS.",
    "depth": "Не удалось построить карты глубины.",
    "consistency": "Не удалось проверить согласованность карт глубины.",
    "fusion": "Не удалось объединить карты глубины.",
    "filtering": "Не удалось получить достоверное плотное облако.",
    "mesh": "Не удалось построить подтверждённую поверхность.",
    "texturing": "Не удалось назначить текстуры по зарегистрированным снимкам.",
    "packaging": "Не удалось упаковать сетку и текстуры в GLB.",
    "validation": "Не удалось проверить сохранённый GLB.",
}


@contextmanager
def stage(root: Path, name: str):
    (root / "stage.txt").write_text(name, encoding="ascii")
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
    except Exception as exc:
        raise PipelineError(
            f"{name}_failed",
            MESSAGES[name],
            "Проверьте файлы запуска, свободное место и качество исходных кадров.",
        ) from exc


def finish_model(root: Path, packet: dict, sparse: dict, stats: dict) -> dict:
    directory = root / "mvs"
    with stage(root, "undistortion"):
        tools = find_tools()
        registered = undistort(root, packet)
        stats["undistorted_images"] = len(registered)
    with stage(root, "conversion"):
        execute(
            tools["InterfaceCOLMAP"],
            directory,
            ["-i", "undistorted", "-o", "scene.mvs"],
            ["scene.mvs"],
        )
    with stage(root, "depth"):
        execute(
            tools["DensifyPointCloud"],
            directory,
            densify_args(estimation=True),
            ["depth_pass.mvs"],
        )
    with stage(root, "consistency"):
        maps = check_depths(directory, registered, stats)
        checksums = fingerprints(directory)
    with stage(root, "fusion"):
        execute(
            tools["DensifyPointCloud"],
            directory,
            densify_args(estimation=False),
            ["fused.mvs", "fused.ply"],
        )
        if checksums != fingerprints(directory):
            raise ValueError("При объединении карты глубины изменились.")
    with stage(root, "filtering"):
        filter_dense(directory, maps, stats)
    with stage(root, "mesh"):
        execute(tools["ReconstructMesh"], directory, MESH_ARGS, ["raw_mesh.ply"])
        filter_mesh(directory, maps, stats)
    with stage(root, "texturing"):
        execute(
            tools["TextureMesh"],
            directory,
            TEXTURE_ARGS,
            ["textured.obj", "textured.mtl"],
        )
        check_atlases(directory)
    candidate = root / "model.pending"
    with stage(root, "packaging"):
        pack_obj(directory / "textured.obj", candidate, sparse["cameras"][0], stats)
    with stage(root, "validation"):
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
