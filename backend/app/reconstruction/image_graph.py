from itertools import combinations
from pathlib import Path

import numpy as np
import pycolmap as colmap

from .feature_extraction import extract
from .geometry_verification import components, verify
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
        )
    camera = db.read_camera(row.camera_id)
    camera.focal_length = image["initial_focal_px"]
    camera.has_prior_focal_length = image["focal_35mm"] is not None
    db.update_camera(camera)
    image.update(
        image_id=row.image_id,
        camera_id=row.camera_id,
        initial_camera=camera.params.tolist(),
        feature_count=len(features.xy),
    )
    db.write_keypoints(row.image_id, features.xy)
    # OpenCV SIFT возвращает целые значения 0..255 в массиве float32.
    db.write_descriptors(
        row.image_id,
        colmap.FeatureDescriptors(
            colmap.FeatureExtractorType.SIFT, features.descriptors.astype(np.uint8)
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
            current = extract(root / image["working"], config)
            _save_features(db, image, current)
            features[image["id"]] = current

        for left, right in combinations(images, 2):
            i, j = left["id"], right["id"]
            a, b = features[i], features[j]
            candidates = match(a.descriptors, b.descriptors, config.ratio)
            f, confirmed = verify(a.xy, b.xy, candidates, config)
            connected = len(confirmed) >= config.min_inliers
            packet["pairs"].append(
                {
                    "images": [i, j],
                    "preliminary": len(candidates),
                    "confirmed": len(confirmed),
                    "connected": connected,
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

    isolated, groups = components(features, edges)
    packet.update(isolated=isolated, components=groups)
