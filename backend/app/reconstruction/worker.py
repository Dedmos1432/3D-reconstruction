"""Изолированный процесс OpenCV, COLMAP и OpenMVS. Ему передаётся подготовленная папка."""

import json
import sys
import traceback
from pathlib import Path

import cv2
import pycolmap

from .geometry_verification import require_scene
from .image_graph import build_graph
from .models import PipelineError, RunConfig
from .pipeline import current_stage, failure, save_json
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


def compute(root: Path, *, full: bool = False) -> None:
    packet = json.loads((root / "img.json").read_text(encoding="utf-8"))
    config = RunConfig.model_validate(packet["config"])
    stats = {
        "opencv": cv2.__version__,
        "pycolmap": pycolmap.__version__,
        "input_count": len(packet["images"]),
    }
    stage = "matching"
    sparse = None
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
        (root / "stage.txt").write_text(stage, encoding="ascii")
        sparse = reconstruct(root, packet, config, stats)
        if full:
            from .full import finish_model

            save_json(root / "sfm.json", sparse)
            output = finish_model(root, packet, sparse, stats)
            stage = "validation"
        else:
            output = sparse
        result = dict(runId=root.name, stage=stage, status="success", **output)
    except PipelineError as exc:
        if exc.__cause__ is not None:
            traceback.print_exc(file=sys.stderr)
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
    except Exception:  # noqa: BLE001 — граница вычислительного процесса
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
    if result["status"] == "error":
        result["stage"] = current_stage(root, stage)
        if sparse is not None:
            result["registered"] = sparse["registered"]
            result["sfm"] = "sfm.json"
    result.update(
        stats=stats,
        images=[{"id": im["id"], "name": im["name"]} for im in packet["images"]],
        isolated=packet.get("isolated", []),
        components=packet.get("components", []),
        unregistered=unregistered(packet, result),
    )
    save_json(root / "result.json", result)


if __name__ == "__main__":
    compute(Path(sys.argv[1]), full="--full" in sys.argv[2:])
