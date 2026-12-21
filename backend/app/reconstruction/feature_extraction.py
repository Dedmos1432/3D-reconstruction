from pathlib import Path

import cv2
import numpy as np

from .models import Features, PipelineError, RunConfig


def extract(path: Path, config: RunConfig) -> Features:
    pixels = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if pixels is None:
        raise PipelineError(
            "invalid_working_image",
            "Не удалось открыть рабочую копию.",
            "Проверьте доступное место и повторите обработку.",
            image=path.name,
        )
    points, descriptors = cv2.SIFT_create(
        nfeatures=config.max_features
    ).detectAndCompute(pixels, None)
    return select_features(
        points, descriptors, pixels.shape, config.max_features, path.name
    )


def select_features(points, descriptors, shape, limit, name):
    """Отбирает целые строки SIFT. При равенстве откликов сохраняется порядок детектора."""

    def damaged():
        return PipelineError(
            "invalid_features",
            "Нарушена структура признаков снимка.",
            "Проверьте исходный снимок и повторите обработку.",
            image=name,
        )

    if not points and descriptors is None:
        return Features(np.empty((0, 2), np.float32), np.empty((0, 128), np.uint8))
    if descriptors is None or descriptors.shape != (len(points), 128):
        raise damaged()
    responses = np.array([p.response for p in points])
    xy = np.asarray([p.pt for p in points], dtype=np.float32).reshape(-1, 2) + 0.5
    height, width = shape
    if (
        not np.isfinite(responses).all()
        or not np.isfinite(xy).all()
        or not ((xy >= 0) & (xy < (width, height))).all()
        or not ((descriptors >= 0) & (descriptors <= 255)).all()
        or not np.equal(descriptors, np.floor(descriptors)).all()
    ):
        raise damaged()

    # OpenCV может вернуть больше nfeatures при одинаковом отклике на границе.
    order = np.argsort(-responses, kind="stable")[:limit]
    return Features(xy[order], descriptors[order].astype(np.uint8))
