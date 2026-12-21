from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field


class RunConfig(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", allow_inf_nan=False, strict=True
    )

    ratio: float = Field(0.8, gt=0, le=0.8)
    min_inliers: int = Field(15, ge=15)
    geometry_error_px: float = Field(2.0, gt=0, le=2)
    min_angle_deg: float = Field(1.0, ge=1, le=90)
    reprojection_error_px: float = Field(4.0, gt=0, le=4)
    use_two_view_tracks: bool = True
    max_image_size: int = Field(1600, ge=64, le=8192)
    max_features: int = Field(8192, ge=8, le=8192)
    retry_image_size: Literal[2400] = 2400

    def first_pass(self):
        # Для диагностических запусков можно выбрать меньший размер.
        return self.model_copy(
            update={"max_image_size": min(1600, self.max_image_size)}
        )

    def second_pass(self):
        return self.model_copy(update={"max_image_size": self.retry_image_size})


@dataclass(frozen=True)
class PhotoInput:
    name: str
    source: Path | BinaryIO
    photo_id: str | None = None


@dataclass(frozen=True)
class Features:
    xy: np.ndarray
    descriptors: np.ndarray


MIN_MESH_POINTS = 15


def mesh_decision(m: int, k: int) -> str:
    """Одинаковый критерий для расчёта и регистрации после перезапуска."""
    if type(m) is not int or type(k) is not int or not 0 <= k <= m:
        raise ValueError("Недопустимые счётчики проверки поверхности.")
    if m < MIN_MESH_POINTS:
        return "too_few_points"
    if 5 * k < 4 * m:
        return "mesh_mismatch"
    return "consistent"


class PipelineError(Exception):
    def __init__(self, code: str, message: str, action: str, **details):
        super().__init__(message)
        self.error = {
            "code": code,
            "message": message,
            "action": action,
            "details": details,
        }
