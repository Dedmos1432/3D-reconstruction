"""Адаптер CPU-сборки OpenMVS 2.4.0 и подготовка камер COLMAP."""

import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pycolmap
from PIL import Image, ImageOps

from .models import PipelineError

TOOLS = ("InterfaceCOLMAP", "DensifyPointCloud", "ReconstructMesh", "TextureMesh")
BUNDLED = Path(__file__).resolve().parents[2] / ".tools/OpenMVS-2.4.0/vc17/x64/Release"


def find_tools() -> dict[str, str]:
    directory = os.getenv("OPENMVS_BIN")
    tools = {}
    for name in TOOLS:
        program = shutil.which(name, path=directory or str(BUNDLED))
        if not program and not directory:
            program = shutil.which(name)
        if not program:
            raise PipelineError(
                "openmvs_missing",
                f"Не найдена программа {name} из OpenMVS.",
                "Установите OpenMVS 2.4.0 и задайте OPENMVS_BIN.",
                tool=name,
            )
        tools[name] = str(Path(program).resolve())
    return tools


def execute(program: str, directory: Path, args: list, outputs: list[str]) -> None:
    command = [program, *map(str, args), "--max-threads", "4"]
    print(command, flush=True)
    try:
        process = subprocess.run(command, cwd=directory, check=False)
    except OSError as exc:
        raise PipelineError(
            "openmvs_unavailable",
            "Не удалось запустить OpenMVS.",
            "Проверьте исполняемые файлы и библиотеки в OPENMVS_BIN.",
            tool=Path(program).stem,
        ) from exc
    missing = [
        name
        for name in outputs
        if not (directory / name).is_file() or not (directory / name).stat().st_size
    ]
    if process.returncode or missing:
        raise PipelineError(
            "openmvs_failed",
            f"Программа {Path(program).stem} не сформировала ожидаемые данные.",
            "Проверьте установку OpenMVS, свободное место и перекрытие снимков.",
            tool=Path(program).stem,
            exit_code=process.returncode,
            missing=missing,
        )


def check_atlases(directory: Path) -> None:
    # Проверяем каждый map_Kd до загрузки OBJ. Некоторые загрузчики игнорируют
    # отсутствующий ресурс и используют цвет материала по умолчанию.
    lines = (directory / "textured.mtl").read_text(encoding="utf-8").splitlines()
    atlases = [
        line.split(maxsplit=1)[1]
        for line in lines
        if line.strip().startswith("map_Kd ")
    ]
    if not atlases or any(
        Path(name).name != name
        or not (directory / name).is_file()
        or not (directory / name).stat().st_size
        for name in atlases
    ):
        raise PipelineError(
            "missing_texture",
            "Для поверхности не удалось получить все текстуры.",
            "Проверьте свободное место и добавьте чёткие ракурсы с общими деталями.",
        )


def undistort(root: Path, packet: dict) -> dict[int, str]:
    """Вернуть камеры к разрешению оригинала без изменения поз и масштаба."""
    model = pycolmap.Reconstruction(root / "sparse")
    inputs = {im["image_id"]: im for im in packet["images"]}
    directory = root / "mvs"
    directory.mkdir()
    full = directory / "original_resolution"
    full.mkdir()
    registered = {}
    for image_id in model.reg_image_ids():
        view = model.image(image_id)
        source = inputs[image_id]
        if view.name != Path(source["working"]).name:
            raise ValueError("Неверная привязка снимка к камере.")
        registered[image_id] = view.name
        with Image.open(root / source["original"], formats=["JPEG"]) as image:
            rgb = ImageOps.exif_transpose(image).convert("RGB")
        rgb.info.clear()
        rgb.save(full / view.name)
        camera = view.camera
        # В M4 каждая фотография имеет собственную камеру SIMPLE_RADIAL.
        if rgb.size != (camera.width, camera.height):
            scale = np.array(rgb.size) / (camera.width, camera.height)
            camera.rescale(*rgb.size)
            for point in view.points2D:
                point.xy = point.xy * scale

    calibrated = directory / "calibrated"
    calibrated.mkdir()
    model.write_binary(calibrated)
    target = directory / "undistorted"
    pycolmap.undistort_images(
        target, calibrated, full, image_names=list(registered.values()), num_threads=2
    )
    corrected = pycolmap.Reconstruction(target / "sparse")
    if set(corrected.reg_image_ids()) != set(registered):
        raise ValueError("Неполный набор камер после коррекции.")
    for image_id, name in registered.items():
        camera = corrected.image(image_id).camera
        with Image.open(target / "images" / name) as image:
            if (
                image.size != (camera.width, camera.height)
                or camera.model_name != "PINHOLE"
            ):
                raise ValueError("Изображение не соответствует исправленной камере.")
            image.verify()
    return registered


def densify_args(*, estimation: bool) -> list:
    # Первый проход вычисляет DMAP. Второй читает уже проверенные карты.
    return [
        "-i",
        "scene.mvs",
        "-o",
        "depth_pass.mvs" if estimation else "fused.mvs",
        "--resolution-level",
        0,
        "--max-resolution",
        1600,
        "--min-resolution",
        320,
        "--number-views",
        4,
        "--number-views-fuse",
        2,
        "--geometric-iters",
        2 if estimation else 0,
        "--postprocess-dmaps",
        1 if estimation else 0,
        "--fusion-mode",
        1 if estimation else 0,
        "--fusion-filter",
        1,
        "--fusion-depth-diff-threshold",
        0.01,
        "--tower-mode",
        0,
        "--remove-dmaps",
        0,
        "--estimate-roi",
        0,
        "--crop-to-roi",
        0,
    ]


MESH_ARGS = [
    "-i",
    "fused.mvs",
    "-p",
    "dense.ply",
    "-o",
    "raw_mesh.ply",
    "--close-holes",
    0,
    "--smooth",
    0,
    "--remove-spikes",
    1,
    "--remove-spurious",
    20,
    "--crop-to-roi",
    0,
    "--decimate",
    1,
]

TEXTURE_ARGS = [
    "-i",
    "fused.mvs",
    "-m",
    "mesh.ply",
    "-o",
    "textured.obj",
    "--export-type",
    "obj",
    "--resolution-level",
    0,
    "--decimate",
    1,
    "--close-holes",
    0,
    "--max-texture-size",
    4096,
    "--global-seam-leveling",
    0,
    "--local-seam-leveling",
    0,
]
