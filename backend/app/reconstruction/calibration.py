"""Пиксельные координаты COLMAP. Центр первого пикселя равен (0.5, 0.5)."""

import numpy as np


def to_working(image: dict, space: str) -> np.ndarray:
    """Матрица перехода из явно указанной системы в рабочие пиксели."""
    w, h = image["original_size"]
    orientation = image["orientation"]
    transforms = {
        1: ((1, 0, 0), (0, 1, 0)),
        2: ((-1, 0, w), (0, 1, 0)),
        3: ((-1, 0, w), (0, -1, h)),
        4: ((1, 0, 0), (0, -1, h)),
        5: ((0, 1, 0), (1, 0, 0)),
        6: ((0, -1, h), (1, 0, 0)),
        7: ((0, -1, h), (-1, 0, w)),
        8: ((0, 1, 0), (-1, 0, w)),
    }
    if orientation not in transforms:
        raise ValueError("Неизвестная ориентация кадра.")
    ow, oh = (h, w) if orientation >= 5 else (w, h)
    sx, sy = image["width"] / ow, image["height"] / oh
    if (
        image["oriented_size"] != [ow, oh]
        or (sx, sy) != (image["scale_x"], image["scale_y"])
        or not (0 < sx <= 1 and 0 < sy <= 1)
    ):
        raise ValueError("Размеры кадра и преобразование не согласованы.")
    if space == "working":
        return np.eye(3)
    scale = np.diag([sx, sy, 1.0])
    if space == "oriented":
        return scale
    if space == "original":
        return scale @ np.array([*transforms[orientation], (0, 0, 1)])
    raise ValueError("Неизвестная система пиксельных координат.")


def working_intrinsics(image: dict) -> np.ndarray:
    # После EXIF оси камеры определены относительно ориентированного снимка.
    prior = image["calibration"]
    transform = to_working(image, prior["space"])
    f = np.array([prior["fx"], prior["fy"]], dtype=float)
    if not np.isfinite(f).all() or not (f > 0).all():
        raise ValueError("Некорректные фокусные расстояния.")
    fx, fy = np.abs(transform[:2, :2]) @ f
    cx, cy, _ = transform @ [prior["cx"], prior["cy"], 1.0]
    if not (0 <= cx < image["width"] and 0 <= cy < image["height"]):
        raise ValueError("Главная точка вне рабочего кадра.")
    return np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1]])


def set_intrinsics(camera, k):
    """У SIMPLE_RADIAL одно фокусное расстояние. При разных масштабах нужны два."""
    fx, fy, cx, cy = k[0, 0], k[1, 1], k[0, 2], k[1, 2]
    if camera.model_name == "SIMPLE_RADIAL" and np.isclose(fx, fy, rtol=1e-12, atol=0):
        camera.params = np.array([fx, cx, cy, camera.params[3]])
        return
    if camera.model_name == "SIMPLE_RADIAL":
        import pycolmap

        distortion = [camera.params[3], 0.0, 0.0, 0.0]
        camera.model = pycolmap.CameraModelId.OPENCV
    elif camera.model_name == "OPENCV":
        distortion = camera.params[4:].tolist()
    else:
        raise ValueError("Неизвестная модель камеры.")
    camera.params = np.array([fx, fy, cx, cy, *distortion])
