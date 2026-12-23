import sqlite3
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx
from PIL import Image

from app.jobs import JobError, JobQueue
from app.jpeg import MAX_BYTES
from app.main import app
from app.projects import ProjectStore
from app.reconstruction.models import PhotoInput, RunConfig
from app.reconstruction.pipeline import run_sfm


def jpeg(n=0, size=(640, 480), orientation=None):
    out = BytesIO()
    exif = Image.Exif()
    if orientation is not None:
        exif[274] = orientation
    Image.new("RGB", size, "red").save(out, "JPEG", exif=exif)
    # Различные неизменные байты даже после сжатия однотонной картинки.
    return out.getvalue() + n.to_bytes(2)


class ProjectTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = ProjectStore(self.root)
        self.addCleanup(
            setattr, app.state, "projects", getattr(app.state, "projects", None)
        )
        app.state.projects = self.store
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        self.addAsyncCleanup(self.client.aclose)
        self.url = "/api/projects/a"
        self.store.create("a", "Комната")
        self.db = sqlite3.connect(self.store.path)
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)

    async def batch(self, *data, project="a"):
        response = await self.client.post(
            f"/api/projects/{project}/photos",
            files=[
                ("photos", (f"{i}.bin", item, "application/octet-stream"))
                for i, item in enumerate(data)
            ],
        )
        self.assertEqual(response.status_code, 200, response.text)
        results = response.json()["results"]
        self.assertEqual(
            [item["index"] for item in results], list(range(1, len(data) + 1))
        )
        return results

    async def test_thumbnail_write_failure_is_local_to_one_item(self):
        original = Image.Image.save
        inputs = [jpeg(i) for i in range(3)]
        attempts = []

        def save(image, target, *args, **kwargs):
            if isinstance(target, Path) and target.name == "thumb.jpg":
                attempts.append(target)
                if len(attempts) == 2:
                    target.write_bytes(b"partial")
                    raise OSError(28, "Нет места")
            return original(image, target, *args, **kwargs)

        with patch.object(Image.Image, "save", save):
            results = await self.batch(*inputs)
        self.assertEqual(
            [item["result"] for item in results], ["added", "storage_error", "added"]
        )
        self.assertIn("место", results[1]["message"])
        rows = self.db.execute("SELECT * FROM photos ORDER BY id").fetchall()
        self.assertEqual(
            [row["client_id"] for row in rows], [results[i]["photoId"] for i in (0, 2)]
        )
        for row, i in zip(rows, (0, 2), strict=True):
            self.assertEqual(
                (self.store.root / row["original"]).read_bytes(), inputs[i]
            )
            with Image.open(self.store.root / row["thumbnail"]) as thumbnail:
                thumbnail.load()
        self.assertEqual(len(list(self.store.root.glob("*.jpg"))), 4)
        self.assertFalse(any(p.is_dir() for p in self.store.root.iterdir()))

    async def test_project_names_and_retry(self):
        for name in (" ", "я" * 101, "а\n", "\tдом", "X\x00", "a\u2028b", "a\x85b"):
            response = await self.client.put("/api/projects/b", data={"name": name})
            self.assertEqual(response.status_code, 422)
        for _ in range(2):
            response = await self.client.put(
                "/api/projects/b", data={"name": "  " + "я" * 100 + " "}
            )
            self.assertEqual(
                response.json(),
                {"projectId": "b", "name": "я" * 100, "id": 2, "includedIds": []},
            )

    async def test_mixed_selection_exif_and_reopen(self):
        first = jpeg(orientation=6)
        result = await self.batch(first, b"", first[:100], b"PNG", jpeg(1), first)
        self.assertEqual(
            [r["result"] for r in result],
            ["added", "empty", "invalid_jpeg", "invalid_jpeg", "added", "duplicate"],
        )
        self.assertTrue(all(r.get("message") for r in result if r["result"] != "added"))
        rows = self.db.execute("SELECT * FROM photos ORDER BY id").fetchall()
        self.assertEqual([r["orientation"] for r in rows], [6, 1])
        self.assertEqual(rows[0]["size"], len(first))
        self.assertEqual((self.store.root / rows[0]["original"]).read_bytes(), first)
        with Image.open(self.store.root / rows[0]["thumbnail"]) as thumb:
            self.assertEqual(thumb.size, (288, 384))
        self.assertEqual(len(list(self.store.root.glob("*.jpg"))), 4)
        key = result[0]["photoId"]
        self.store.create("b", "Комната")
        other = (await self.batch(first, project="b"))[0]
        self.assertEqual(other["result"], "added")
        denied = await self.client.put(f"/api/projects/b/photos/{key}?included=false")
        self.assertEqual(denied.status_code, 404)
        response = await self.client.put(f"{self.url}/photos/{key}?included=false")
        self.assertFalse(response.json()["included"])
        name = self.db.execute(
            "SELECT name FROM projects WHERE client_id='a'"
        ).fetchone()[0]
        response = await self.client.put(self.url, data={"name": name})
        self.assertEqual(response.json()["includedIds"], [result[4]["photoId"]])
        app.state.projects = ProjectStore(self.root)
        restored = (await self.batch(first))[0]
        self.assertEqual((restored["photoId"], restored["result"]), (key, "restored"))
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM photos").fetchone()[0], 3
        )

    async def test_header_limits_before_decode_and_exact_bytes(self):
        good = jpeg(size=(480, 480))
        small = jpeg(size=(480, 479))
        large = jpeg(size=(12001, 480))
        # Заменяем размеры SOF, не выделяя память под 50 млн пикселей.
        pos = good.index(b"\xff\xc0") + 5
        huge = good[:pos] + (5001).to_bytes(2) + (10000).to_bytes(2) + good[pos + 4 :]
        with patch(
            "PIL.JpegImagePlugin.JpegImageFile.load", side_effect=AssertionError
        ):
            result = await self.batch(
                small, large, huge, jpeg(orientation=0), jpeg(orientation=9)
            )
            self.assertEqual(
                [r["result"] for r in result],
                ["invalid_dimensions"] * 3 + ["invalid_orientation"] * 2,
            )
            with self.assertRaisesRegex(Exception, "25 МиБ"):
                self.store.add("a", "big", BytesIO(good.ljust(MAX_BYTES + 1, b"x")))
        result = await self.batch(good, jpeg(size=(12000, 480), orientation=8))
        self.assertEqual([r["result"] for r in result], ["added", "added"])
        self.assertEqual(
            self.store.add("a", "exact", BytesIO(jpeg(2).ljust(MAX_BYTES, b"x")))[
                "result"
            ],
            "added",
        )

    async def test_limit_including_restore_and_concurrent_last_slot(self):
        result = await self.batch(*(jpeg(i) for i in range(81)))
        self.assertEqual([r["result"] for r in result], ["added"] * 80 + ["full"])
        first = result[0]["photoId"]
        self.store.include("a", first, False)

        def add(i):
            try:
                return self.store.add("a", str(i), BytesIO(jpeg(i)))["result"]
            except JobError as exc:
                return exc.error["code"]

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(add, (80, 81)), ["added", "full"])
        self.assertEqual((await self.batch(jpeg()))[0]["result"], "full")
        with self.assertRaises(JobError):
            self.store.include("a", first, True)
        self.store.include("a", result[1]["photoId"], False)
        self.assertEqual((await self.batch(jpeg()))[0]["photoId"], first)
        self.assertEqual(
            self.db.execute("SELECT SUM(included) FROM photos").fetchone()[0], 80
        )

    async def test_rollback_and_hash_match_with_different_bytes(self):
        with patch("app.jpeg.hashlib.sha256") as sha:
            sha.return_value.hexdigest.return_value = "a" * 64
            results = [
                self.store.add("a", str(i), BytesIO(jpeg(n)))["result"]
                for i, n in enumerate([1, 2, 1])
            ]
        self.assertEqual(results, ["added", "added", "duplicate"])
        before = set(self.store.root.iterdir())
        self.db.execute(
            "CREATE TRIGGER fail BEFORE INSERT ON photos BEGIN SELECT RAISE(ABORT,'test'); END"
        )
        self.assertEqual((await self.batch(jpeg(3)))[0]["result"], "storage_error")
        self.assertEqual(set(self.store.root.iterdir()), before)

    def test_launch_bounds_queue_and_cli(self):
        queue = JobQueue(self.root)

        def submit(n):
            queue.submit(
                "a",
                "r",
                [str(i) for i in range(n)],
                [BytesIO(jpeg(i)) for i in range(n)],
                RunConfig(),
            )

        for count in (2, 81):
            with self.assertRaises(JobError):
                submit(count)
        self.assertFalse((queue.root / "r").exists())
        submit(80)
        self.assertEqual(len(queue.status("r")["photoIds"]), 80)
        samples = (PhotoInput(str(i), BytesIO(jpeg(i))) for i in range(81))
        self.assertEqual(
            run_sfm(samples, self.root)["error"]["code"], "too_many_images"
        )
