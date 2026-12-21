"""Граница M4 → M5. Проверка размеров BLOB до передачи SQLite в нативный mapper."""

import hashlib
import json
import sqlite3
from contextlib import closing
from itertools import combinations

import numpy as np
import pycolmap
from PIL import Image

from .calibration import to_working, working_intrinsics
from .geometry_verification import components
from .models import PipelineError


def require(condition):
    if not condition:
        raise ValueError("Нарушена структура IMG.")


def check_file(root, image, key, name, size, digest=None):
    path = root / name
    require(image[key] == name and path.resolve().is_relative_to(root.resolve()))
    if digest:
        with path.open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == digest)
    with Image.open(path, formats=["PNG" if key == "working" else "JPEG"]) as data:
        if size:
            require(data.size == tuple(size))
        if key == "original":
            require(data.getexif().get(274, 1) == image["orientation"])
        data.verify()


def check_frame(db, root, im, config):
    tag, idx = im["id"], im["image_id"]
    w, h = im["width"], im["height"]
    require(type(idx) is int and idx > 0 and type(w) is int and type(h) is int)
    to_working(im, "original")
    require(max(w, h) == min(max(im["original_size"]), config.max_image_size))
    require(abs(im["scale_x"] - im["scale_y"]) * min(im["oriented_size"]) <= 1)
    check_file(
        root, im, "original", f"originals/{tag}.jpg", im["original_size"], im["sha256"]
    )
    check_file(root, im, "working", f"images/{tag}.png", (w, h), im["working_sha256"])
    check_file(root, im, "thumbnail", f"thumbnails/{tag}.jpg", None)
    row = db.execute(
        """SELECT i.name,i.camera_id,c.model,c.width,c.height,c.params
        FROM images i JOIN cameras c USING(camera_id) WHERE i.image_id=?""",
        (idx,),
    ).fetchone()
    model = im["camera_model"]
    require(model in ("SIMPLE_RADIAL", "OPENCV"))
    require(
        row
        and row[:5]
        == (
            tag + ".png",
            im["camera_id"],
            int(getattr(pycolmap.CameraModelId, model)),
            w,
            h,
        )
    )
    params = np.frombuffer(row[5], dtype="<f8")
    require(len(params) == (4 if model == "SIMPLE_RADIAL" else 8))
    require(np.isfinite(params).all() and np.array_equal(params, im["initial_camera"]))
    k = working_intrinsics(im)
    expected = [k[0, 0], k[1, 1], k[0, 2], k[1, 2]]
    require(
        np.allclose(
            ([params[0], *params[:3]] if len(params) == 4 else params[:4]),
            expected,
            rtol=1e-12,
            atol=1e-9,
        )
    )
    count = im["feature_count"]
    require(type(count) is int and 0 <= count <= config.max_features)
    desc = db.execute(
        "SELECT type,rows,cols,coalesce(length(data),0) FROM descriptors WHERE image_id=?",
        (idx,),
    ).fetchone()
    require(desc == (int(pycolmap.FeatureExtractorType.SIFT), count, 128, count * 128))
    rows, cols, blob = db.execute(
        "SELECT rows,cols,data FROM keypoints WHERE image_id=?", (idx,)
    ).fetchone()
    require((rows, cols) == (count, 2) and len(blob or b"") == count * 8)
    xy = np.frombuffer(blob or b"", dtype="<f4").reshape(count, 2)
    require(np.isfinite(xy).all() and ((xy >= 0) & (xy < (w, h))).all())


def check_pairs(db, packet, frames, minimum):
    remaining = set(combinations(frames, 2))
    edges = []
    totals = {"matches": 0, "two_view_geometries": 0}
    for pair in packet["pairs"]:
        a, b = pair["images"]
        remaining.remove((a, b))
        left, right = frames[a], frames[b]
        i, j = left["image_id"], right["image_id"]
        limits = [left["feature_count"], right["feature_count"]]
        key = pycolmap.image_pair_to_pair_id(i, j)
        total, confirmed = pair["preliminary"], pair["confirmed"]
        require(0 <= confirmed <= total <= limits[0])
        require(pair["connected"] == (confirmed >= minimum))
        if pair["connected"]:
            edges.append((a, b))
            require(pair["confirmed_indices"] is None)
        elif confirmed:
            indices = np.asarray(pair["confirmed_indices"])
            require(indices.shape == (confirmed, 2) and indices.dtype.kind in "iu")
            require(((indices >= 0) & (indices < limits)).all())
        else:
            require(pair["confirmed_indices"] == [])
        for table, count in (
            ("matches", total),
            ("two_view_geometries", confirmed if pair["connected"] else 0),
        ):
            if not count:
                continue
            totals[table] += 1
            rows, cols, blob = db.execute(
                f"SELECT rows,cols,data FROM {table} WHERE pair_id=?", (key,)
            ).fetchone()
            require((rows, cols) == (count, 2) and len(blob) == 8 * count)
            pairs = np.frombuffer(blob, dtype="<u4").reshape(count, 2)
            # COLMAP записывает в первый столбец индексы кадра с меньшим image_id.
            if not (pairs < (limits if i < j else limits[::-1])).all():
                raise PipelineError(
                    "invalid_img",
                    "В паре снимков указана отсутствующая точка.",
                    "Проверьте файлы проекта и повторите обработку.",
                    photo_ids=[a, b],
                )
            if table == "two_view_geometries":
                matrix, kind = db.execute(
                    "SELECT F,config FROM two_view_geometries WHERE pair_id=?", (key,)
                ).fetchone()
                require(kind == int(pycolmap.TwoViewGeometryConfiguration.UNCALIBRATED))
                f = np.frombuffer(matrix, dtype="<f8").reshape(3, 3)
                require(
                    np.isfinite(f).all()
                    and np.allclose(f if i < j else f.T, pair["matrix"])
                )
    require(not remaining)
    for table, expected in totals.items():
        require(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == expected)
    isolated, groups = components(frames, edges)
    require(len(groups) == 1 and len(groups[0]) >= 3)
    require(packet["eligible"] == groups[0] and packet["components"] == groups)
    require(packet["isolated"] == isolated)


def validate_img(work, packet, config):
    """При несоответствии даже одной пары не открывать базу через pycolmap."""
    root = work.root
    frame = None
    try:
        require(packet["runId"] == work.run and packet["passNumber"] == work.pass_no)
        require(packet["config"] == config.model_dump())
        require(
            json.loads((root / "config.json").read_text(encoding="utf8"))
            == packet["config"]
        )
        require(
            packet["coordinate_space"] == "working"
            and packet["pixel_center"] == [0.5, 0.5]
        )
        require(packet["descriptor_bytes"] == 128 and packet["point_index_base"] == 0)
        require(packet["database"] == "database.db")
        if work.store:
            require(
                work.store.matches_inputs(
                    work.run, work.pass_no, packet["images"], packet["config"]
                )
            )
        path = root / "database.db"
        require(path.resolve().parent == root.resolve())
        frames = {im["id"]: im for im in packet["images"]}
        count = len(frames)
        require(3 <= count == len(packet["images"]) <= 80)
        for key in ("image_id", "photo_id", "camera_id"):
            require(len({im[key] for im in frames.values()}) == count)
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            for table in ("images", "cameras", "keypoints", "descriptors"):
                require(
                    db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == count
                )
            for index, frame in enumerate(frames.values(), 1):
                require(frame["id"] == f"p{index:06d}")
                check_frame(db, root, frame, config)
            frame = None
            check_pairs(db, packet, frames, config.min_inliers)
        with path.open("rb") as stream:
            require(
                hashlib.file_digest(stream, "sha256").hexdigest()
                == packet["database_sha256"]
            )
    except (
        ValueError,
        TypeError,
        OSError,
        KeyError,
        IndexError,
        ArithmeticError,
        sqlite3.Error,
    ) as exc:
        details = {"photo_id": frame["id"]} if frame else {}
        raise PipelineError(
            "invalid_img",
            "Повреждены или несовместимы данные снимков перед SfM.",
            "Проверьте файлы проекта и повторите обработку исходных снимков.",
            **details,
        ) from exc
