"""Локальный запуск: python -m app.sfm <папка> [--config JSON]."""

import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from .reconstruction.models import PhotoInput, RunConfig
from .reconstruction.pipeline import run_reconstruction, run_sfm


class Parser(argparse.ArgumentParser):
    def format_help(self):
        return super().format_help().replace("usage:", "Запуск", 1)

    def error(self, message):
        self.exit(
            2, "Проверьте аргументы. Для справки выполните python -m app.sfm -h.\n"
        )


def main(argv=None) -> int:
    parser = Parser(
        add_help=False,
        prog="python -m app.sfm",
        usage="%(prog)s ПАПКА [--config ФАЙЛ] [--work-dir КАТАЛОГ] [--full]",
        description="Реконструкция по JPEG из одной папки. По умолчанию выполняется только SfM.",
    )
    inputs = parser.add_argument_group("Входные данные")
    options = parser.add_argument_group("Параметры")
    inputs.add_argument("folder", type=Path, metavar="ПАПКА", help="Снимки JPG и JPEG")
    options.add_argument("--config", type=Path, metavar="ФАЙЛ", help="Настройки JSON")
    options.add_argument(
        "--work-dir",
        type=Path,
        default=Path("work"),
        metavar="КАТАЛОГ",
        help="Родительская папка запусков, по умолчанию work",
    )
    options.add_argument(
        "--full", action="store_true", help="Продолжить через OpenMVS до GLB"
    )
    options.add_argument("-h", "--help", action="help", help="Показать справку")
    args = parser.parse_args(argv)
    try:
        config = (
            RunConfig.model_validate_json(args.config.read_text(encoding="utf-8-sig"))
            if args.config
            else RunConfig()
        )
        photos = [
            PhotoInput(path.name, path)
            for path in sorted(args.folder.iterdir())
            if path.is_file() and path.suffix.lower() in {".jpg", ".jpeg"}
        ]
    except (OSError, ValidationError, UnicodeError):
        print("Проверьте путь к фотографиям и параметры файла JSON.", file=sys.stderr)
        return 2

    run = run_reconstruction if args.full else run_sfm
    result = run(photos, args.work_dir, config)
    # Большой массив координат доступен в файле, в терминале достаточно сводки.
    summary = {k: v for k, v in result.items() if k not in ("points", "cameras")}
    path = args.work_dir / result["runId"] / "result.json"
    if result.get("model"):
        summary["model"] = str((path.parent / result["model"]).resolve())
    if path.is_file():
        summary["result"] = str(path.resolve())
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "success" else 1


if __name__ == "__main__":
    sys.exit(main())
