import hashlib
from itertools import combinations
from pathlib import Path

import pycolmap as colmap

from .calibration import set_intrinsics, working_intrinsics
from .feature_extraction import extract
from .geometry_verification import components, homography, verify
from .matching import match
from .models import Features, PipelineError, RunConfig


def _save_features(db, image: dict, features: Features):
    name = Path(image["working"]).name
    row = db.read_image_with_name(name)
    if row is None:
        raise PipelineError(
            "image_import_failed",
            "COLMAP не прочитал рабочее изображение.",
            "Повторите обработку с исправным JPEG.",
            photo=image["name"],
            photo_id=image["id"],
        )
    camera = db.read_camera(row.camera_id)
    set_intrinsics(camera, working_intrinsics(image))
    camera.has_prior_focal_length = image["focal_35mm"] is not None
    db.update_camera(camera)
    image.update(
        image_id=row.image_id,
        camera_id=row.camera_id,
        initial_camera=camera.params.tolist(),
        camera_model=camera.model_name,
        feature_count=len(features.xy),
    )
    db.write_keypoints(row.image_id, features.xy)
    db.write_descriptors(
        row.image_id,
        colmap.FeatureDescriptors(
            colmap.FeatureExtractorType.SIFT, features.descriptors
        ),
    )


def build_graph(root: Path, packet: dict, config: RunConfig) -> None:
    images = packet["images"]
    database = root / packet["database"]
    # import_images в pycolmap 4.2.1 открывает только существующую БД.
    colmap.Database.open(database).close()
    colmap.import_images(
        database,
        root / "images",
        camera_mode=colmap.CameraMode.PER_IMAGE,
        options=colmap.ImageReaderOptions(camera_model="SIMPLE_RADIAL"),
    )
    features = {}
    edges = []
    with colmap.Database.open(database) as db:
        for image in images:
            try:
                current = extract(root / image["working"], config)
            except PipelineError as exc:
                exc.error["details"]["photo_id"] = image["id"]
                raise
            _save_features(db, image, current)
            features[image["id"]] = current

        for left, right in combinations(images, 2):
            i, j = left["id"], right["id"]
            a, b = features[i], features[j]
            candidates = match(a.descriptors, b.descriptors, config.ratio)
            f, confirmed = verify(a.xy, b.xy, candidates, config)
            plane = homography(a.xy, b.xy, candidates, config.geometry_error_px)
            connected = len(confirmed) >= config.min_inliers
            packet["pairs"].append(
                {
                    "images": [i, j],
                    "preliminary": len(candidates),
                    "confirmed": len(confirmed),
                    "connected": connected,
                    "homography": plane,
                    # Рёбра читаются из two_view_geometries по двум image_id.
                    # Слабые пары сохраняются отдельно и не попадут в mapper.
                    "confirmed_indices": None if connected else confirmed.tolist(),
                    "model": "F" if f is not None else None,
                    "matrix": f.tolist() if f is not None else None,
                }
            )
            ids = left["image_id"], right["image_id"]
            if len(candidates):
                db.write_matches(*ids, candidates)
            if connected:
                edges.append((i, j))
                geometry = colmap.TwoViewGeometry(
                    config=int(colmap.TwoViewGeometryConfiguration.UNCALIBRATED),
                    F=f,
                    inlier_matches=confirmed,
                )
                db.write_two_view_geometry(*ids, geometry)

    with database.open("rb") as stream:
        packet["database_sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
    packet["coordinate_space"] = "working"
    models = {im["camera_model"] for im in images}
    packet["camera_model"] = next(iter(models)) if len(models) == 1 else "PER_IMAGE"
    isolated, groups = components(features, edges)
    excluded = []
    for image in images:
        if image["id"] in isolated:
            empty = not image["feature_count"]
            excluded.append(
                {
                    "id": image["id"],
                    "photo_id": image["photo_id"],
                    "code": "no_features" if empty else "isolated",
                    "reason": "На снимке не найдено точек SIFT."
                    if empty
                    else "Нет геометрически подтверждённых связей с другими кадрами.",
                }
            )
    packet.update(isolated=isolated, components=groups, excluded=excluded)
