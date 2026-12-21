"""REC_004. Сверка поверхности по рабочим наблюдениям до текстурирования."""

from itertools import combinations

import numpy as np
import pycolmap

from .models import MIN_MESH_POINTS, PipelineError, mesh_decision
from .raycast import RayIndex

MAX_ERROR_PX = 4.0
VISIBILITY_EPS = 1e-7


class View:
    """Камера SfM до коррекции искажений, в том же разрешении, что и SIFT."""

    def __init__(self, record):
        self.camera = pycolmap.Camera(
            model=record["model"],
            width=record["width"],
            height=record["height"],
            params=record["params"],
        )
        self.center = np.asarray(record["center"], dtype=np.float64)
        self.rotation = np.asarray(record["R"], dtype=np.float64)
        self.photo_id = record["photo_id"]

    def ray(self, xy):
        normalized = self.camera.cam_from_img(xy)
        if normalized is None or not np.isfinite(normalized).all():
            raise ValueError("Не удалось обратить искажения камеры.")
        return self.rotation.T @ [*normalized, 1.0]

    def project(self, xyz):
        local = self.rotation @ (xyz - self.center)
        if local[2] <= 0:
            return None
        pixel = self.camera.img_from_cam(local)
        if (
            pixel is not None
            and 0 <= pixel[0] < self.camera.width
            and 0 <= pixel[1] < self.camera.height
        ):
            return pixel
        return None


def widest_pair(point, views):
    """При равном угле выбираем первую пару по числовым ID кадров COLMAP."""
    observations = sorted(point["observations"], key=lambda obs: obs["image_id"])
    xyz = np.asarray(point["xyz"])
    return max(
        combinations(observations, 2),
        key=lambda pair: pycolmap.calculate_triangulation_angle(
            views[pair[0]["image_id"]].center,
            views[pair[1]["image_id"]].center,
            xyz,
        ),
    )


def compare_surface(vertices, faces, sparse):
    views = {c["image_id"]: View(c) for c in sparse["cameras"]}
    origins, directions, targets, measured = [], [], [], []
    pairs = []
    for point in sparse["points"]:
        if len(point["observations"]) < 2:
            continue
        first, second = widest_pair(point, views)
        source = views[first["image_id"]]
        target = views[second["image_id"]]
        if (
            source is target
            or first["photo_id"] != source.photo_id
            or second["photo_id"] != target.photo_id
            or not np.isfinite([first["xy"], second["xy"]]).all()
        ):
            raise ValueError("Наблюдение не соответствует кадру.")
        pairs.append((source.photo_id, target.photo_id))
        origins.append(source.center)
        directions.append(source.ray(first["xy"]))
        targets.append(target)
        measured.append(second["xy"])

    m = len(origins)
    counts = {"missed": 0, "outside": 0, "occluded": 0, "reprojection": 0}
    if not m:
        return {"m": 0, "k": 0, **counts}
    mesh = RayIndex(vertices, faces)
    origins = np.asarray(origins)
    directions = np.asarray(directions)
    distance = mesh.first_hit(origins, directions)
    hits = np.flatnonzero(np.isfinite(distance))
    counts["missed"] = m - len(hits)
    xyz = origins[hits] + directions[hits] * distance[hits, None]
    centers = np.asarray([targets[i].center for i in hits]).reshape(-1, 3)
    # У второго луча точка поверхности соответствует ровно t=1. Более
    # раннее пересечение закрывает её. Допуск безразмерный и учитывает округление.
    second_hits = mesh.first_hit(centers, xyz - centers)
    matched = np.zeros(m, dtype=bool)
    for i, hit, t in zip(hits, xyz, second_hits, strict=True):
        pixel = targets[i].project(hit)
        if pixel is None:
            counts["outside"] += 1
        elif abs(t - 1.0) > VISIBILITY_EPS:
            counts["occluded"] += 1
        elif np.linalg.norm(pixel - measured[i]) > MAX_ERROR_PX:
            counts["reprojection"] += 1
        else:
            matched[i] = True
    failed = sorted({key for i in np.flatnonzero(~matched) for key in pairs[i]})
    return {"m": m, "k": int(matched.sum()), **counts, "failed_views": failed}


def check_surface(vertices, faces, sparse, stats):
    report = compare_surface(vertices, faces, sparse)
    failed_views = report.pop("failed_views", [])
    stats["mesh_check"] = report
    m, k = report["m"], report["k"]
    reason = report["reason"] = mesh_decision(m, k)
    if reason == "consistent":
        return
    if reason == "too_few_points":
        message = f"Для сверки сетки нужно не менее {MIN_MESH_POINTS} точек. Проверено {m}, совпало {k}."
    else:
        message = f"Сетка не согласуется со снимками. Совпало {k} из {m} точек, требуется не менее 80 %."
    raise PipelineError(
        "mesh_verification_failed",
        message,
        "Доснимите общие детали с разных позиций и повторите построение.",
        **report,
        photo_ids=sparse["registered"] if reason == "too_few_points" else failed_views,
    )
