from pathlib import Path

import numpy as np
import pycolmap as colmap

from .img_validation import validate_img
from .models import PipelineError, RunConfig
from .quality import filter_model
from .workspace import Workspace


def mapper_options(config: RunConfig, names: list[str]):
    options = colmap.IncrementalPipelineOptions()
    options.image_names = names
    options.init_num_trials = 1
    options.extract_colors = False  # Цвета читаются после выбора единственной модели.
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
        or not np.allclose(r.T @ r, np.eye(3), atol=1e-7)
        or not np.isclose(np.linalg.det(r), 1, atol=1e-7)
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


def map_scene(root, packet, options, stats):
    """Один вызов COLMAP на неупорядоченную пару, без перезапуска run()."""
    images = {im["id"]: im["image_id"] for im in packet["images"]}
    candidates = sorted(
        (pair for pair in packet["pairs"] if pair["connected"]),
        key=lambda pair: (-pair["confirmed"], pair["images"]),
    )
    with colmap.Database.open(root / packet["database"]) as db:
        cache = colmap.DatabaseCache.create(
            db,
            colmap.DatabaseCacheOptions(
                min_num_matches=options.min_num_matches,
                image_names=set(options.image_names),
            ),
        )
    attempts = stats["initial_pairs"] = []
    tried = set()
    selected = None
    registered = set()
    for pair in candidates:
        key = tuple(sorted(images[tag] for tag in pair["images"]))
        if key in tried or registered.intersection(key):
            continue
        tried.add(key)
        options.init_image_id1, options.init_image_id2 = key
        manager = colmap.ReconstructionManager()
        pipeline = colmap.IncrementalPipeline(options, cache, manager)
        mapper = colmap.IncrementalMapper(cache)
        status = pipeline.reconstruct(mapper, options.get_mapper(), False)
        record = {
            "images": pair["images"],
            "image_ids": list(key),
            "status": status.name,
            "accepted": False,
        }
        attempts.append(record)
        if not manager.size():
            record["reason"] = "initialization_rejected"
            continue
        model = manager.get(0)
        record["registered"] = model.num_reg_images()
        if manager.size() > 1 or (
            registered and registered.isdisjoint(model.reg_image_ids())
        ):
            raise PipelineError(
                "multiple_models",
                "Восстановлены две отдельные сцены.",
                "Доснимите переход между частями помещения с общими деталями.",
            )
        if (
            selected is not None
            or model.num_reg_images() < 3
            or model.num_points3D() == 0
        ):
            record["reason"] = (
                "no_independent_scene" if selected else "insufficient_reconstruction"
            )
            continue
        selected = model
        record["accepted"] = True
        registered = set(model.reg_image_ids())
        if len(registered) == len(options.image_names):
            break
    if selected is None:
        raise PipelineError(
            "triangulation_failed",
            "Ни одна начальная пара не дала устойчивую сцену с тремя камерами.",
            "Смените точку съёмки для большего параллакса, сохранив общие детали.",
            photo_ids=packet["eligible"],
            attempts=len(attempts),
        )
    return selected


def reconstruct(
    root: Path, packet: dict, config: RunConfig, stats: dict, *, work=None
) -> dict:
    validate_img(work or Workspace(root), packet, config)
    if work is not None:
        work.stage("sfm")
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
    model = map_scene(root, packet, options, stats)
    stats["models"] = 1
    stats["registered_per_model"] = [model.num_reg_images()]
    require_model({0: model})
    model.extract_colors_for_all_images(root / "images", num_threads=2)
    stats["points_before_validation"] = model.num_points3D()

    adjustment = colmap.BundleAdjustmentOptions()
    adjustment.ceres.loss_function_type = colmap.LossFunctionType.HUBER
    adjustment.ceres.solver_options.num_threads = 2
    adjustment.print_summary = False
    colmap.bundle_adjustment(model, adjustment)
    registered = sorted(model.reg_image_ids())
    cameras = [camera_record(model.image(i), active[i]["id"]) for i in registered]
    points = filter_model(
        model, config, stats, photo_ids={i: active[i]["id"] for i in registered}
    )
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
