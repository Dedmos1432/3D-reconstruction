import hashlib
import math
from contextlib import nullcontext
from pathlib import Path
from struct import error as StructError

from PIL import Image, ImageOps

from ..jpeg import copy_original, read_jpeg
from .models import PhotoInput, PipelineError, RunConfig


def _number(value):
    try:
        number = float(value)
        return number if math.isfinite(number) and number > 0 else None
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None


def prepare(photo: PhotoInput, photo_id: str, root: Path, config: RunConfig) -> dict:
    # Имя из запроса используется только как метаданные, никогда как путь.
    original = root / "originals" / f"{photo_id}.jpg"
    working = root / "images" / f"{photo_id}.png"
    thumbnail = root / "thumbnails" / f"{photo_id}.jpg"
    source = photo.source
    try:
        stream = source.open("rb") if isinstance(source, Path) else nullcontext(source)
        with stream as incoming:
            digest = copy_original(incoming, original)
    except PipelineError as exc:
        exc.error["details"]["photo"] = photo.name
        raise
    except OSError as exc:
        raise PipelineError(
            "copy_failed",
            "Не удалось скопировать снимок.",
            "Проверьте доступ к файлу и свободное место.",
            photo=photo.name,
        ) from exc

    try:
        with read_jpeg(original) as image:
            exif = image.getexif()
            orientation = exif.get(274, 1)
            info = exif.get_ifd(34665) if 34665 in exif else exif
            focal35 = _number(info.get(41989))
            focal_mm = _number(info.get(37386))
            original_size = image.size
            pixels = ImageOps.exif_transpose(image).convert("RGB")
    except PipelineError as exc:
        exc.error["details"]["photo"] = photo.name
        raise
    except (
        OSError,
        ValueError,
        SyntaxError,
        TypeError,
        OverflowError,
        StructError,
        Image.DecompressionBombError,
    ) as exc:
        raise PipelineError(
            "invalid_jpeg",
            "Не удалось декодировать исходный JPEG.",
            "Проверьте формат и целостность снимка.",
            photo=photo.name,
        ) from exc

    # PNG без метаданных исключает повторный поворот при чтении COLMAP.
    oriented_width, oriented_height = pixels.size
    pixels.info.clear()
    pixels.thumbnail((config.max_image_size,) * 2, Image.Resampling.LANCZOS)
    pixels.save(working)
    width, height = pixels.size
    with working.open("rb") as stream:
        working_digest = hashlib.file_digest(stream, "sha256").hexdigest()
    # EXIF относится к исходному кадру. При его отсутствии используем
    # начальное приближение уже в рабочей системе координат.
    cw, ch = original_size if focal35 else (width, height)
    focal = max(cw, ch) * (focal35 / 36 if focal35 else 1.2)
    pixels.thumbnail((384, 384), Image.Resampling.LANCZOS)
    pixels.save(thumbnail, quality=88)
    return {
        "id": photo_id,
        "name": photo.name,
        "photo_id": photo.photo_id or photo_id,
        "sha256": digest,
        "working_sha256": working_digest,
        "calibration": {
            "space": "original" if focal35 else "working",
            "fx": focal,
            "fy": focal,
            "cx": cw / 2,
            "cy": ch / 2,
        },
        "original": original.relative_to(root).as_posix(),
        "working": working.relative_to(root).as_posix(),
        "thumbnail": thumbnail.relative_to(root).as_posix(),
        "original_size": list(original_size),
        "orientation": orientation,
        "oriented_size": [oriented_width, oriented_height],
        "scale_x": width / oriented_width,
        "scale_y": height / oriented_height,
        "width": width,
        "height": height,
        "focal_mm": focal_mm,
        "focal_35mm": focal35,
        "initial_focal_px": max(width, height) * (focal35 / 36 if focal35 else 1.2),
    }
