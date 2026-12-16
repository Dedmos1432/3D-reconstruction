"""Изолированный процесс OpenCV и COLMAP. Ему передаётся подготовленная папка."""

import json
import sys
import traceback
from pathlib import Path

import cv2
import pycolmap

from .geometry_verification import require_scene
from .image_graph import build_graph
from .models import PipelineError, RunConfig
from .pipeline import failure, save_json
from .sfm import reconstruct


def unregistered(packet: dict, result: dict) -> list[dict]:
    unused = []
    for image in packet["images"]:
        photo_id = image["id"]
        if photo_id in result.get("registered", []):
            continue
        if photo_id in packet.get("isolated", []):
            reason = "Нет геометрически подтверждённых связей с другими кадрами."
            code = "isolated"
        elif result["status"] == "error":
            reason = result["error"]["message"]
            code = result["error"]["code"]
        else:
            code = "pose_not_registered"
            reason = "COLMAP не зарегистрировал положение камеры в общей сцене."
        unused.append(
            {
                "photo_id": photo_id,
                "name": image["name"],
                "code": code,
                "reason": reason,
            }
        )
    return unused


def compute(root: Path) -> None:
    packet = json.loads((root / "img.json").read_text(encoding="utf-8"))
    config = RunConfig.model_validate(packet["config"])
    stats = {
        "opencv": cv2.__version__,
        "pycolmap": pycolmap.__version__,
        "input_count": len(packet["images"]),
    }
    stage = "matching"
    try:
        cv2.setNumThreads(2)
        build_graph(root, packet, config)
        stats.update(
            features=sum(i["feature_count"] for i in packet["images"]),
            pairs=len(packet["pairs"]),
            edges=sum(p["connected"] for p in packet["pairs"]),
            isolated=len(packet["isolated"]),
            components=len(packet["components"]),
        )
        try:
            packet["eligible"] = require_scene(packet["images"], packet["components"])
        finally:
            save_json(root / "img.json", packet)
        stage = "sfm"
        (root / "mapper.started").touch()
        sparse = reconstruct(root, packet, config, stats)
        result = dict(runId=root.name, stage=stage, status="success", **sparse)
    except PipelineError as exc:
        result = failure(root.name, stage, exc)
    except OSError:
        result = failure(
            root.name,
            stage,
            PipelineError(
                "storage_error",
                "Не удалось прочитать или записать файлы запуска.",
                "Проверьте права на запись и свободное место.",
            ),
        )
    except Exception:
        traceback.print_exc(file=sys.stderr)  # Только локальный diagnostics.log.
        result = failure(
            root.name,
            stage,
            PipelineError(
                "computation_failed",
                "Не удалось завершить вычисления.",
                "Проверьте установку библиотек и повторите обработку.",
            ),
        )
    result.update(
        stats=stats,
        images=[{"id": im["id"], "name": im["name"]} for im in packet["images"]],
        isolated=packet.get("isolated", []),
        components=packet.get("components", []),
        unregistered=unregistered(packet, result),
    )
    save_json(root / "result.json", result)


if __name__ == "__main__":
    compute(Path(sys.argv[1]))
