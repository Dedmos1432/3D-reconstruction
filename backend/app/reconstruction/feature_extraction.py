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
    if not points or descriptors is None:
        return Features(np.empty((0, 2), np.float32), np.empty((0, 128), np.float32))

    # В COLMAP центр верхнего левого пикселя имеет координаты (0.5, 0.5).
    xy = np.array([p.pt for p in points], dtype=np.float32) + 0.5
    height, width = pixels.shape
    valid = ((xy >= 0) & (xy < (width, height))).all(axis=1)
    return Features(xy[valid], descriptors[valid])
