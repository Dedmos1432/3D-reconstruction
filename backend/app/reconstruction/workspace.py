"""M8. Рабочие файлы одной попытки. Диагностический CLI не требует БД проектов."""

import json
from pathlib import Path

STAGES = {
    "preparation": "PREPARATION",
    "matching": "MATCHING",
    "img_validation": "MATCHING",
    "sfm": "SFM",
    "undistortion": "MVS",
    "conversion": "MVS",
    "depth": "MVS",
    "consistency": "MVS",
    "fusion": "MVS",
    "filtering": "MVS",
    "mesh": "MESH_GENERATION",
    "mesh_verification": "MESH_VERIFICATION",
    "texturing": "TEXTURING",
    "packaging": "SAVING",
    "validation": "SAVING",
}


def save_json(path: Path, value: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(path)


class Workspace:
    def __init__(self, root: Path, managed=False):
        self.root = root
        self.store = None
        self.run = root.name
        self.pass_no = 1
        # У диагностического CLI первый проход по-прежнему хранится в корне запуска.
        if not managed and root.name == "pass-2":
            self.run = root.parent.name
            self.pass_no = 2
        if managed:
            from ..runs import RunStore

            self.run = root.parent.name
            self.store = RunStore(root.parents[2], initialize=False)
            state = self.store.status(self.run)
            self.pass_no = state["passNumber"]
            self.project = state["projectId"]
            if root != self.store.folder(self.run, self.pass_no):
                raise ValueError("Неверный каталог прохода.")

    def stage(self, name):
        if self.store:
            self.store.checkpoint(self.run, self.pass_no, STAGES[name])
        (self.root / "stage.txt").write_text(name, encoding="ascii")

    def publish(self, kind, data):
        data.update(runId=self.run, passNumber=self.pass_no)
        path = self.root / f"{kind}.json"
        save_json(path, data)
        if self.store:
            self.store.checkpoint(
                self.run, self.pass_no, "MATCHING" if kind == "img" else "MVS", kind
            )
        return path.name

    def load(self, kind):
        path = self.root / f"{kind}.json"
        if self.store:
            path = self.store.artifact(self.run, self.pass_no, kind)
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["runId"] != self.run or data["passNumber"] != self.pass_no:
            raise ValueError("Промежуточные данные другого запуска или прохода.")
        return data

    def load_scene(self):
        geo = self.load("geo")
        scene = json.loads((self.root / geo["sfm"]).read_text(encoding="utf-8"))
        if (
            scene["registered"] != geo["registered"]
            or any(
                not (self.root / geo[key]).is_file()
                for key in ("dense", "cloud", "dense_observations")
            )
            or {frame["id"] for frame in geo["frames"]} != set(scene["registered"])
            or (scene["runId"], scene["passNumber"]) != (self.run, self.pass_no)
            or any(not (self.root / key).is_file() for key in geo["originals"].values())
        ):
            raise ValueError("Неполные данные сцены.")
        return scene
