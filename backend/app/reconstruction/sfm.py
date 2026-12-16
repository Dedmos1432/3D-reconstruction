from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pycolmap as colmap

from .models import PipelineError, RunConfig
from .quality import filter_model


def mapper_options(config: RunConfig, names: list[str]):
    options = colmap.IncrementalPipelineOptions()
    options.image_names = names
    options.min_num_matches = config.min_inliers
    # Не маскируем распад сцены выбором самого большого результата.
    options.multiple_models = True
    options.min_model_size = 2
    options.structure_less_registration_fallback = False
    options.random_seed = 42
    options.num_threads = 2
    options.ba_use_gpu = False
    options.mapper.init_max_error = config.geometry_error_px
    options.mapper.filter_min_tri_angle = config.min_angle_deg
    options.mapper.filter_max_reproj_error = config.reprojection_error_px
    options.triangulation.min_angle = config.min_angle_deg
    options.triangulation.ignore_two_view_tracks = not config.use_two_view_tracks
    options.triangulation.merge_max_reproj_error = config.reprojection_error_px
    options.triangulation.complete_max_reproj_error = config.reprojection_error_px
    return options


def require_model(models: dict):
    if len(models) > 1:
        raise PipelineError(
            "multiple_models",
            "COLMAP восстановил несколько отдельных сцен.",
            "Добавьте промежуточные ракурсы с общими деталями.",
            models=len(models),
        )
    if not models:
        raise PipelineError(
            "triangulation_failed",
            "Не удалось восстановить камеры и начать устойчивую триангуляцию.",
            "Снимите помещение с разных точек, сохранив перекрытие кадров.",
        )
    model = next(iter(models.values()))
    if model.num_reg_images() < 3 or model.num_points3D() == 0:
        raise PipelineError(
            "insufficient_reconstruction",
            "Для единой сцены нужны три зарегистрированных снимка и облако точек.",
            "Добавьте резкие снимки с других позиций.",
            registered=model.num_reg_images(),
            points=model.num_points3D(),
        )
    return model


def camera_record(image, photo_id: str) -> dict:
    camera = image.camera
    pose = image.cam_from_world()
    k = camera.calibration_matrix()
    r = pose.rotation.matrix()
    t = pose.translation
    if (
        not all(np.isfinite(v).all() for v in (camera.params, k, r, t))
        or k[0, 0] <= 0
        or k[1, 1] <= 0
    ):
        raise PipelineError(
            "invalid_camera",
            "Не удалось определить параметры камеры.",
            "Проверьте снимок и добавьте другие ракурсы.",
            photo_id=photo_id,
        )
    return {
        "photo_id": photo_id,
        "camera_id": camera.camera_id,
        "image_id": image.image_id,
        "model": camera.model_name,
        "width": camera.width,
        "height": camera.height,
        "params": camera.params.tolist(),
        "K": k.tolist(),
        "R": r.tolist(),
        "t": t.tolist(),
        "center": image.projection_center().tolist(),
    }


def reconstruct(root: Path, packet: dict, config: RunConfig, stats: dict) -> dict:
    active = {
        im["image_id"]: im for im in packet["images"] if im["id"] in packet["eligible"]
    }
    names = [Path(im["working"]).name for im in active.values()]
    options = mapper_options(config, names)
    if not options.check():
        raise PipelineError(
            "invalid_options",
            "Параметры не поддерживаются установленным COLMAP.",
            "Проверьте конфигурацию запуска и версию pycolmap.",
        )
    stats["initial_pair_min_angle_deg"] = options.mapper.init_min_tri_angle
    stats["initial_pair_min_inliers"] = options.mapper.init_min_num_inliers
    stats["absolute_pose_min_inliers"] = options.mapper.abs_pose_min_num_inliers
    with TemporaryDirectory(dir=root) as temp:
        models = colmap.incremental_mapping(
            root / packet["database"], root / "images", temp, options=options
        )
    stats["models"] = len(models)
    stats["registered_per_model"] = [m.num_reg_images() for m in models.values()]
    model = require_model(models)
    stats["points_before_validation"] = model.num_points3D()

    adjustment = colmap.BundleAdjustmentOptions()
    adjustment.ceres.loss_function_type = colmap.LossFunctionType.HUBER
    adjustment.ceres.solver_options.num_threads = 2
    adjustment.print_summary = False
    colmap.bundle_adjustment(model, adjustment)
    registered = sorted(model.reg_image_ids())
    cameras = [camera_record(model.image(i), active[i]["id"]) for i in registered]
    points = filter_model(model, config, stats)
    stats["registered"] = len(registered)
    sparse = root / "sparse"
    sparse.mkdir()
    model.write_binary(sparse)
    model.export_PLY(root / "cloud.ply")
    return {
        "registered": [camera["photo_id"] for camera in cameras],
        "cameras": cameras,
        "points": points,
        "cloud": "cloud.ply",
        "sparse": "sparse",
    }
