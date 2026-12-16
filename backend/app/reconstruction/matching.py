import cv2
import numpy as np


def match(first: np.ndarray, second: np.ndarray, ratio: float) -> np.ndarray:
    """Точные два ближайших соседа по L2 в направлении i → j, i < j."""
    if len(first) == 0 or len(second) < 2:
        return np.empty((0, 2), np.uint32)
    candidates = cv2.BFMatcher(cv2.NORM_L2).knnMatch(first, second, k=2)
    accepted = []
    for neighbors in candidates:
        if len(neighbors) == 2:
            best, other = neighbors
            if other.distance > 0 and best.distance / other.distance < ratio:
                accepted.append((best.queryIdx, best.trainIdx))
    return np.asarray(accepted, dtype=np.uint32).reshape(-1, 2)
