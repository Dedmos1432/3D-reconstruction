"""Контроль REC_003 для бинарных карт глубины OpenMVS 2.4.0."""

import hashlib
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .models import PipelineError

TOLERANCE = 0.01
BATCH = 65536
HEADER = struct.Struct("<2sBB4I2fH")


@dataclass
class DepthMap:
    image_id: int
    name: str
    k: np.ndarray
    rotation: np.ndarray
    center: np.ndarray
    depth: np.ndarray
    offset: int
    filename: str | None = None

    @classmethod
    def read(cls, path: Path):
        # Layout HeaderDepthDataRaw + имя + ID опорного и соседей + K,R,C.
        with path.open("rb") as src:
            magic, flags, _, iw, ih, w, h, _, _, length = HEADER.unpack(
                src.read(HEADER.size)
            )
            if (
                magic != b"DR"
                or not flags & 1
                or flags & ~15
                or not 0 < w <= iw
                or not 0 < h <= ih
            ):
                raise ValueError("Неверный заголовок DMAP.")
            name = Path(src.read(length).decode("utf-8")).name
            (count,) = struct.unpack("<I", src.read(4))
            if not 0 < count < 256:
                raise ValueError("Неверное число камер в DMAP.")
            image_id = struct.unpack(f"<{count}I", src.read(count * 4))[0]
            calibration = np.fromfile(src, dtype="<f8", count=21)
            if calibration.size != 21 or not np.isfinite(calibration).all():
                raise ValueError("Не удалось прочитать параметры камеры DMAP.")
            k = calibration[:9].reshape(3, 3)
            rotation = calibration[9:18].reshape(3, 3)
            center = calibration[18:]
            offset = src.tell()
            channels = 1 + 3 * bool(flags & 2) + bool(flags & 4) + bool(flags & 8)
            if path.stat().st_size != offset + w * h * channels * 4:
                raise ValueError("Неполный файл глубины.")
            depth = np.fromfile(src, dtype="<f4", count=w * h).reshape(h, w)
        depth[~np.isfinite(depth) | (depth <= 0)] = 0
        return cls(image_id, name, k, rotation, center, depth, offset, path.name)

    def project(self, xyz):
        camera = (xyz - self.center) @ self.rotation.T
        z = camera[:, 2]
        uv = (camera @ self.k.T)[:, :2]
        with np.errstate(divide="ignore", invalid="ignore"):
            uv /= z[:, None]
        return uv, z

    def supported(self, uv, z):
        h, w = self.depth.shape
        # K из DMAP уже учитывает начало координат OpenMVS в центре пикселя.
        visible = (
            np.isfinite(z)
            & (z > 0)
            & (uv[:, 0] >= 0)
            & (uv[:, 0] < w - 0.5)
            & (uv[:, 1] >= 0)
            & (uv[:, 1] < h - 0.5)
        )
        x, y = (uv[visible] + 0.5).astype(np.int32).T
        observed = self.depth[y, x]
        projected = z[visible]
        visible[visible] = (
            np.isfinite(observed)
            & (observed > 0)
            & (np.abs(projected - observed) <= TOLERANCE * projected)
        )
        return visible

    def consistent_depth(self, maps):
        # Для всех опорных кадров используем один и тот же исходный набор карт.
        result = np.zeros_like(self.depth)
        indices = np.flatnonzero(self.depth)
        inverse = np.linalg.inv(self.k)
        for start in range(0, len(indices), BATCH):
            y, x = np.unravel_index(indices[start : start + BATCH], self.depth.shape)
            pixels = np.column_stack((x, y, np.ones(len(x))))
            coords = (pixels @ inverse.T) * self.depth[y, x, None]
            world = coords @ self.rotation + self.center
            valid = np.zeros(len(world), dtype=bool)
            for other in maps:
                if other.image_id == self.image_id:
                    continue
                pending = ~valid
                if not pending.any():
                    break
                valid[pending] = other.supported(*other.project(world[pending]))
            result[y[valid], x[valid]] = self.depth[y[valid], x[valid]]
        return result


def fingerprints(directory: Path) -> dict[str, str]:
    hashes = {}
    for path in directory.glob("depth*.dmap"):
        with path.open("rb") as stream:
            hashes[path.name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return hashes


def check_calibration(view, corrected):
    """У COLMAP центр первого пикселя (0.5, 0.5), у DMAP он (0, 0)."""
    camera = corrected.camera
    h, w = view.depth.shape
    k = (
        np.diag([w / camera.width, h / camera.height, 1.0])
        @ camera.calibration_matrix()
    )
    k[:2, 2] -= 0.5
    if (
        view.name != corrected.name
        or not np.allclose(k, view.k, atol=1e-4, rtol=0)
        or not np.allclose(
            corrected.cam_from_world().rotation.matrix(),
            view.rotation,
            atol=1e-7,
            rtol=0,
        )
        or not np.allclose(
            corrected.projection_center(), view.center, atol=1e-7, rtol=1e-7
        )
    ):
        raise PipelineError(
            "depth_camera_mismatch",
            "Карта глубины не соответствует камере.",
            "Повторите построение с исходными снимками и проверьте калибровку.",
            image_id=view.image_id,
        )


def check_depths(
    directory: Path, registered: dict[int, str], stats: dict, *, corrected=None
):
    files = sorted(directory.glob("depth*.dmap"))
    maps = [DepthMap.read(path) for path in files]
    if len(maps) != len(registered) or {m.image_id: m.name for m in maps} != registered:
        raise PipelineError(
            "missing_depth_maps",
            "OpenMVS не создал карты глубины для всех зарегистрированных камер.",
            "Добавьте перекрывающиеся снимки с разных позиций и проверьте файлы.",
            expected=len(registered),
            actual=len(maps),
            missing_image_ids=sorted(set(registered) - {m.image_id for m in maps}),
        )
    if corrected is not None:
        for view in maps:
            check_calibration(view, corrected.image(view.image_id))
    raw = directory / "raw_depth"
    raw.mkdir()
    stats["depth_maps"] = []
    for path, reference in zip(files, maps):
        filtered = reference.consistent_depth(maps)
        stats["depth_maps"].append(
            {
                "image_id": reference.image_id,
                "positive": int(np.count_nonzero(reference.depth)),
                "confirmed": int(np.count_nonzero(filtered)),
            }
        )
        # Сохраняем первоначальный DMAP и все служебные каналы OpenMVS.
        original = path.rename(raw / path.name)
        data = bytearray(original.read_bytes())
        start = reference.offset
        data[start : start + filtered.nbytes] = filtered.tobytes()
        path.write_bytes(data)
    if sum(row["confirmed"] > 0 for row in stats["depth_maps"]) < 2:
        raise PipelineError(
            "inconsistent_depth",
            "Нет глубин, подтверждённых другими снимками.",
            "Снимите больше общих деталей при равномерном освещении.",
        )
    return [DepthMap.read(path) for path in files]
