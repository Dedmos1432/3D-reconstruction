import math
from itertools import combinations

import numpy as np
import pycolmap as colmap

from .geometry_verification import components
from .models import PipelineError, RunConfig


def _check_point(model, point, centers, config: RunConfig):
    xyz = point.xyz
    views = []
    errors = []
    if not np.isfinite(xyz).all():
        return None
    for observation in point.track.elements:
        image_id = observation.image_id
        image = model.image(image_id)
        camera_point = image.cam_from_world() * xyz
        if not np.isfinite(camera_point).all() or camera_point[2] <= 0:
            return None
        # Проекция через модель камеры учитывает радиальное искажение.
        projected = image.camera.img_from_cam(camera_point)
        if projected is None:
            return None
        measured = image.point2D(observation.point2D_idx).xy
        error = float(np.linalg.norm(projected - measured))
        if not math.isfinite(error) or error > config.reprojection_error_px:
            return None
        views.append(image_id)
        errors.append(error)

    angles = (
        math.degrees(colmap.calculate_triangulation_angle(centers[i], centers[j], xyz))
        for i, j in combinations(views, 2)
        if i != j
    )
    best_angle = max(angles, default=0.0)
    if not math.isfinite(best_angle) or best_angle < config.min_angle_deg:
        return None
    return views, errors, best_angle


def filter_model(model, config: RunConfig, stats: dict) -> list[dict]:
    """Повторная проверка каждой точки после последней совместной оптимизации."""
    centers = {i: model.image(i).projection_center() for i in model.reg_image_ids()}
    points = []
    observation_errors = []
    best_angles = []
    edges = set()
    for point_id in sorted(model.point3D_ids()):
        point = model.point3D(point_id)
        checked = _check_point(model, point, centers, config)
        if checked is None:
            model.delete_point3D(point_id)
            continue
        views, errors, angle = checked
        observation_errors.extend(errors)
        best_angles.append(angle)
        edges.update((views[0], other) for other in views[1:])
        points.append(
            {
                "id": point_id,
                "xyz": point.xyz.tolist(),
                "rgb": point.color.tolist(),
                "track_length": len(views),
            }
        )

    stats.update(points=len(points), observations=len(observation_errors))
    if not points:
        raise PipelineError(
            "triangulation_failed",
            "После проверки триангуляции не осталось точек.",
            "Сместите камеру между снимками, сохранив общие детали.",
        )
    isolated, groups = components(centers, edges)
    if isolated or len(groups) != 1 or not model.is_valid():
        raise PipelineError(
            "inconsistent_model",
            "Камеры не связаны в единую разреженную сцену.",
            "Добавьте перекрывающиеся ракурсы между частями помещения.",
        )
    model.update_point_3d_errors()
    stats.update(
        min_best_angle_deg=min(best_angles),
        mean_reprojection_px=float(np.mean(observation_errors)),
        max_reprojection_px=max(observation_errors),
    )
    return points
