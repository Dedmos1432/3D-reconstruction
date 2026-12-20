from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field


class RunConfig(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", allow_inf_nan=False, strict=True
    )

    ratio: float = Field(0.8, gt=0, lt=1)
    min_inliers: int = Field(15, ge=8)
    geometry_error_px: float = Field(2.0, gt=0)
    min_angle_deg: float = Field(1.0, gt=0, le=90)
    reprojection_error_px: float = Field(4.0, gt=0)
    use_two_view_tracks: bool = True
    max_image_size: int = Field(1600, ge=64, le=8192)
    max_features: int = Field(4096, ge=8, le=30000)
    retry_image_size: Literal[2400] = 2400


@dataclass(frozen=True)
class PhotoInput:
    name: str
    source: Path | BinaryIO


@dataclass(frozen=True)
class Features:
    xy: np.ndarray
    descriptors: np.ndarray


class PipelineError(Exception):
    def __init__(self, code: str, message: str, action: str, **details):
        super().__init__(message)
        self.error = {
            "code": code,
            "message": message,
            "action": action,
            "details": details,
        }
