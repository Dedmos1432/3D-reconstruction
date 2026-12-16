import hashlib
import math
import shutil
from contextlib import nullcontext
from pathlib import Path
from struct import error as StructError

from PIL import Image, ImageOps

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
        with stream as incoming, original.open("xb") as output:
            shutil.copyfileobj(incoming, output)
    except OSError as exc:
        raise PipelineError(
            "copy_failed",
            "Не удалось скопировать снимок.",
            "Проверьте доступ к файлу и свободное место.",
            photo=photo.name,
        ) from exc

    try:
        with Image.open(original, formats=["JPEG"]) as image:
            image.load()
            exif = image.getexif()
            orientation = exif.get(274)
            info = exif.get_ifd(34665) if 34665 in exif else exif
            focal35 = _number(info.get(41989))
            focal_mm = _number(info.get(37386))
            original_size = image.size
            pixels = ImageOps.exif_transpose(image).convert("RGB")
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
    pixels.info.clear()
    pixels.thumbnail((config.max_image_size,) * 2, Image.Resampling.LANCZOS)
    pixels.save(working)
    width, height = pixels.size
    pixels.thumbnail((384, 384), Image.Resampling.LANCZOS)
    pixels.save(thumbnail, quality=88)
    with original.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {
        "id": photo_id,
        "name": photo.name,
        "sha256": digest,
        "original": original.relative_to(root).as_posix(),
        "working": working.relative_to(root).as_posix(),
        "thumbnail": thumbnail.relative_to(root).as_posix(),
        "original_size": list(original_size),
        "orientation": orientation if orientation in range(1, 9) else None,
        "width": width,
        "height": height,
        "focal_mm": focal_mm,
        "focal_35mm": focal35,
        "initial_focal_px": max(width, height) * (focal35 / 36 if focal35 else 1.2),
    }
