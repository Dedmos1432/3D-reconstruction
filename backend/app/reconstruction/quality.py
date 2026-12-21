import math
from itertools import combinations

import numpy as np
import pycolmap as colmap

from .geometry_verification import components
from .models import PipelineError, RunConfig


def _check_point(model, point, centers, config: RunConfig, photo_ids):
    xyz = point.xyz
    views = []
    observations = []
    rejected = []
    if not np.isfinite(xyz).all():
        return None
    for observation in point.track.elements:
        image_id = observation.image_id
        image = model.image(image_id)
        camera_point = image.cam_from_world() * xyz
        projected = None
        if np.isfinite(camera_point).all() and camera_point[2] > 0:
            projected = image.camera.img_from_cam(camera_point)
        measured = image.point2D(observation.point2D_idx).xy
        error = (
            float(np.linalg.norm(projected - measured))
            if projected is not None
            else math.inf
        )
        if not math.isfinite(error) or error > config.reprojection_error_px:
            rejected.append((image_id, observation.point2D_idx))
            continue
        views.append(image_id)
        observations.append(
            {
                "image_id": image_id,
                "photo_id": photo_ids[image_id],
                "point2D_idx": observation.point2D_idx,
                "xy": measured.tolist(),
                "depth": float(camera_point[2]),
                "error_px": error,
            }
        )

    angles = (
        math.degrees(colmap.calculate_triangulation_angle(centers[i], centers[j], xyz))
        for i, j in combinations(views, 2)
        if i != j
    )
    best_angle = max(angles, default=0.0)
    if not math.isfinite(best_angle) or best_angle < config.min_angle_deg:
        return None
    return views, observations, best_angle, rejected


def filter_model(
    model, config: RunConfig, stats: dict, *, photo_ids: dict
) -> list[dict]:
    """Повторная проверка каждой точки после последней совместной оптимизации."""
    centers = {i: model.image(i).projection_center() for i in model.reg_image_ids()}
    points = []
    observation_errors = []
    best_angles = []
    edges = set()
    removed = 0
    for point_id in sorted(model.point3D_ids()):
        point = model.point3D(point_id)
        checked = _check_point(model, point, centers, config, photo_ids)
        if checked is None:
            removed += len(point.track.elements)
            model.delete_point3D(point_id)
            continue
        views, observations, angle, rejected = checked
        # Здесь гарантированы как минимум два корректных наблюдения.
        for image_id, idx in rejected:
            model.delete_observation(image_id, idx)
        removed += len(rejected)
        observation_errors.extend(obs["error_px"] for obs in observations)
        best_angles.append(angle)
        edges.update((views[0], other) for other in views[1:])
        points.append(
            {
                "id": point_id,
                "xyz": point.xyz.tolist(),
                "rgb": point.color.tolist(),
                "track_length": len(views),
                "max_angle_deg": angle,
                "observations": observations,
            }
        )

    stats.update(
        points=len(points),
        observations=len(observation_errors),
        removed_observations=removed,
    )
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
