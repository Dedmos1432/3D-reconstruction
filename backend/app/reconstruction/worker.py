"""Изолированный процесс OpenCV, COLMAP и OpenMVS. Ему передаётся подготовленная папка."""

import hashlib
import json
import sys
import traceback
from pathlib import Path

import cv2
import pycolmap

from .geometry_verification import require_scene
from .image_graph import build_graph
from .models import PipelineError, RunConfig
from .pipeline import current_stage, failure
from .sfm import reconstruct
from .workspace import Workspace, save_json


def unregistered(packet: dict, result: dict) -> list[dict]:
    unused = []
    exclusions = {item["id"]: item["reason"] for item in packet.get("excluded", [])}
    groups = {
        key: index
        for index, group in enumerate(packet.get("components", []), 1)
        for key in group
    }
    for image in packet["images"]:
        photo_id = image["id"]
        if photo_id in result.get("registered", []):
            continue
        if photo_id in exclusions:
            reason = exclusions[photo_id]
            code = "isolated"
        elif result["status"] == "error":
            reason = result["error"]["message"]
            code = result["error"]["code"]
            if code == "insufficient_connectivity" and photo_id in groups:
                reason = f"Группа {groups[photo_id]}. Нет общей связной серии."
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


def compute(root: Path, *, full: bool = False, managed: bool = False) -> None:
    work = Workspace(root, managed)
    packet = json.loads((root / "img.json").read_text(encoding="utf-8"))
    config = RunConfig.model_validate(packet["config"])
    stats = {
        "opencv": cv2.__version__,
        "pycolmap": pycolmap.__version__,
        "input_count": len(packet["images"]),
        "max_original_side": max(max(im["original_size"]) for im in packet["images"]),
    }
    stage = "matching"
    sparse = None
    try:
        cv2.setNumThreads(2)
        if packet.get("runId") != work.run or packet.get("passNumber") != work.pass_no:
            raise PipelineError(
                "invalid_img",
                "Исходные данные другого запуска или прохода.",
                "Повторите обработку снимков выбранного проекта.",
            )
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
        except PipelineError as exc:
            exc.error["details"].update(
                isolated=packet["isolated"],
                passNumber=work.pass_no,
                excluded=packet["excluded"],
            )
            packet["eligible"] = []
            packet["error"] = exc.error
            raise
        finally:
            work.publish("img", packet)
        stage = "img_validation"
        work.stage(stage)
        try:
            candidate = work.load("img")
        except (KeyError, TypeError, OSError, ValueError) as exc:
            raise PipelineError(
                "invalid_img",
                "Не удалось прочитать данные текущего прохода.",
                "Проверьте файлы запуска и повторите обработку.",
            ) from exc
        sparse = reconstruct(root, candidate, config, stats, work=work)
        packet = candidate
        stage = "sfm"
        if full:
            from .full import finish_model

            sparse.update(runId=work.run, passNumber=work.pass_no)
            save_json(root / "sfm.json", sparse)
            output = finish_model(root, packet, sparse, stats, work=work)
            with (root / output["model"]).open("rb") as model:
                output["modelSha256"] = hashlib.file_digest(model, "sha256").hexdigest()
            stage = "validation"
        else:
            output = sparse
        result = dict(runId=work.run, stage=stage, status="success", **output)
    except PipelineError as exc:
        if exc.__cause__ is not None:
            traceback.print_exc(file=sys.stderr)
        details = exc.error["details"]
        if missing := details.get("missing_image_ids"):
            details["photo_ids"] = [
                im["id"] for im in packet["images"] if im.get("image_id") in missing
            ]
        if "image_id" in details:
            for im in packet["images"]:
                if im.get("image_id") == details["image_id"]:
                    details["photo_id"] = im["id"]
                    break
        result = failure(work.run, stage, exc)
    except OSError:
        result = failure(
            work.run,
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
            work.run,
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
            details = result["error"]["details"]
            if not {"photo_id", "photo_ids"}.intersection(details) and result[
                "stage"
            ] in ("texturing", "packaging", "validation"):
                details["photo_ids"] = sparse["registered"]
            result["registered"] = sparse["registered"]
            result["sfm"] = "sfm.json"
    result.update(
        passNumber=work.pass_no,
        stats=stats,
        images=[
            {"id": im["id"], "name": im["name"], "photo_id": im["photo_id"]}
            for im in packet["images"]
        ],
        isolated=packet.get("isolated", []),
        components=packet.get("components", []),
        unregistered=unregistered(packet, result),
    )
    if managed:
        result["projectId"] = work.project
    try:
        save_json(root / "result.json", result)
    except OSError:
        if __name__ == "__main__":
            sys.exit(74)
        raise


if __name__ == "__main__":
    compute(
        Path(sys.argv[1]),
        full="--full" in sys.argv[2:],
        managed="--managed" in sys.argv[2:],
    )
