"""Единые правила IN_001–002 для импорта, очереди, диагностики и CLI."""

import hashlib
from pathlib import Path
from struct import error as StructError
from typing import BinaryIO

from PIL import Image

from .reconstruction.models import PipelineError

MAX_BYTES = 26_214_400
MAX_PHOTOS = 80
CHUNK = 256 * 1024


def copy_original(source: BinaryIO, target: Path) -> str:
    digest = hashlib.sha256()
    size = 0
    with target.open("xb") as output:
        while block := source.read(min(CHUNK, MAX_BYTES + 1 - size)):
            size += len(block)
            if size > MAX_BYTES:
                raise PipelineError(
                    "too_large",
                    "Размер JPEG превышает 25 МиБ.",
                    "Выберите файл меньшего размера.",
                )
            output.write(block)
            digest.update(block)
        if not size:
            raise PipelineError("empty", "Файл пуст.", "Выберите непустой JPEG.")
    return digest.hexdigest()


def same_bytes(first: Path, second: Path) -> bool:
    if first.stat().st_size != second.stat().st_size:
        return False
    with first.open("rb") as left, second.open("rb") as right:
        while block := left.read(CHUNK):
            if block != right.read(len(block)):
                return False
        return not right.read(1)


def read_jpeg(path: Path) -> Image.Image:
    """copy_original уже ограничил объём. Декодируем только после проверки заголовка."""
    try:
        with Image.open(path, formats=["JPEG"]) as image:
            width, height = image.size
            if not (
                480 <= width <= 12000
                and 480 <= height <= 12000
                and width * height <= 50_000_000
            ):
                raise PipelineError(
                    "invalid_dimensions",
                    "Размеры снимка вне допустимых границ.",
                    "Выберите JPEG со сторонами 480–12 000 пикселей и до 50 млн пикселей.",
                )
            orientation = image.getexif().get(274, 1)
            if type(orientation) is not int or not 1 <= orientation <= 8:
                raise PipelineError(
                    "invalid_orientation",
                    "Некорректная ориентация EXIF.",
                    "Выберите снимок с ориентацией 1–8 или без этого тега.",
                )
            image.load()
            if image.im.size != (width, height):
                raise ValueError("Размер после декодирования отличается от заголовка.")
            # После load() пиксели остаются доступны за пределами файлового контекста.
            return image
    except (
        OSError,
        ValueError,
        SyntaxError,
        TypeError,
        IndexError,
        OverflowError,
        StructError,
        Image.DecompressionBombError,
    ) as exc:
        raise PipelineError(
            "invalid_jpeg",
            "Не удалось декодировать JPEG.",
            "Проверьте формат и целостность снимка.",
        ) from exc
