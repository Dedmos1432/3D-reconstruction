"""Регистрация и сбои на независимых копиях реального результата M6."""

import hashlib
import os
import shutil
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from app.errors import JobError
from app.jobs import finish, recover_job
from app.reconstruction.glb import MAX_MODEL_BYTES, validate_glb
from app.reconstruction.models import RunConfig
from app.reconstruction.pipeline import process_run
from app.runs import RunStore


@skipUnless(
    os.getenv("SFM_TEST_IMAGES") and os.getenv("MVS_TEST") == "1",
    "Для регистрации нужны реальные снимки и OpenMVS.",
)
class RegistrationTests(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        store = RunStore(cls.root)
        store.projects.create("room", "Кухня")
        ids = []
        for path in sorted(Path(os.environ["SFM_TEST_IMAGES"]).iterdir()):
            if path.suffix.lower() in {".jpg", ".jpeg"}:
                key = f"photo{len(ids)}"
                with path.open("rb") as stream:
                    store.projects.add("room", key, stream)
                ids.append(key)
        cls.results = {}
        # Два независимых расчёта. Откладываем только подтверждение результатов.
        for run in ("first", "second"):
            with patch("app.runs.time.time_ns", return_value=123456):
                store.enqueue("room", run, ids, RunConfig(), 2)
            if store.claim() != run:
                raise AssertionError(run)
            folder = store.folder(run)
            folder.mkdir(parents=True)
            inputs, config = store.inputs(run)
            result = process_run(folder, inputs, config, full=True, managed=True)
            if result["status"] != "success":
                raise AssertionError(result.get("error"))
            cls.results[run] = result
        cls.database = store.projects.path

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = RunStore(Path(tmp.name))
        shutil.copyfile(self.database, self.store.projects.path)
        for run in self.results:
            src = self.root / "jobs" / run / "pass-1"
            dest = self.store.folder(run)
            dest.mkdir(parents=True)
            for name in ("result.json", "model.glb", "sfm.json"):
                shutil.copyfile(src / name, dest / name)
        self.file = self.store.folder("first") / "model.glb"

    def confirm(self, run="first"):
        return finish(self.store, run, self.results[run])

    def test_lost_ack_before_and_after_commit_and_reverse_order(self):
        store = self.store
        complete = store.complete
        with patch("app.jobs.process_run") as compute:
            for run, committed in (("second", True), ("first", False)):
                calls = []

                def uncertain(*args, calls=calls, committed=committed, **kwargs):
                    calls.append(args[0])
                    if len(calls) == 1:
                        if committed:
                            complete(*args, **kwargs)
                        raise sqlite3.OperationalError("Потеря подтверждения")
                    complete(*args, **kwargs)

                with patch.object(store, "complete", side_effect=uncertain):
                    key = self.confirm(run)
                    self.assertIsNotNone(key)
                    self.assertEqual(key, self.confirm(run))
                    self.assertEqual(len(calls), 1 if committed else 2)
                state = store.status(run, "room")
                self.assertEqual(state["modelId"], key)
                self.assertEqual(state["status"], "READY")
                store.discard_unregistered(run, 1)
                self.assertTrue(store.model_path(run, "room").is_file())
                self.assertEqual(store.history("room")["latestModelRunId"], "second")
            compute.assert_not_called()
        with store.projects.transaction(write=False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM models").fetchone()[0], 2)
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())

    def test_interrupted_publication_keeps_last_real_model_and_frame_ids(self):
        self.confirm()
        folder = self.store.folder("second")
        (folder / "model.glb").rename(folder / "model.pending")
        (folder / "result.json").unlink()
        recover_job(self.store, "second")
        state = self.store.status("second", "room")
        self.assertEqual((state["status"], state["currentStage"]), ("ERROR", "SAVING"))
        self.assertEqual(state["error"]["code"], "interrupted")
        self.assertEqual(
            set(state["error"]["details"]["photoIds"]), set(state["photoIds"])
        )
        self.assertFalse((folder / "model.pending").exists())
        self.assertIsNone(state["modelId"])
        self.assertEqual(self.store.history("room")["latestModelRunId"], "first")
        validate_glb(
            self.store.model_path("first", "room"), self.results["first"]["modelSha256"]
        )

    def test_recover_from_disk_after_unavailable_database(self):
        with (
            patch.object(self.store, "complete", side_effect=sqlite3.OperationalError),
            self.assertRaises(sqlite3.OperationalError),
        ):
            self.confirm()
        self.assertTrue(self.file.exists())
        self.assertIsNone(self.store.status("first")["modelId"])
        restored = RunStore(self.store.work)
        with patch("app.jobs.process_run") as compute:
            recover_job(restored, "first")
            recover_job(restored, "first")
            compute.assert_not_called()
        self.assertEqual(restored.status("first")["status"], "READY")
        with restored.projects.transaction(write=False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM models").fetchone()[0], 1)

    def test_corrupt_matching_hash_and_oversized_files_are_not_published(self):
        for run in ("first", "second"):
            path = self.store.folder(run) / "model.glb"
            with path.open("r+b") as out:
                if run == "first":
                    out.write(b"FAIL")
                else:
                    out.truncate(MAX_MODEL_BYTES + 1)
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            result = {**self.results[run], "modelSha256": digest}
            finish(self.store, run, result)
            state = self.store.status(run)
            self.assertEqual(state["status"], "ERROR")
            code = "invalid_glb" if run == "first" else "glb_too_large"
            self.assertEqual(state["error"]["code"], code)
            self.assertIsNone(state["modelId"])
            self.assertIsNone(state["modelUrl"])
            self.assertFalse(path.exists())
            with self.assertRaises(JobError):
                self.store.model_path(run, "room")

    def test_wrong_owner_and_bad_digest_do_not_register(self):
        for change in ({"projectId": "other"}, {"runId": "second"}, {"passNumber": 2}):
            with self.assertRaises(JobError):
                finish(self.store, "first", {**self.results["first"], **change})
        self.store.discard_unregistered("first", 1)
        self.assertTrue(self.file.is_file())
        finish(self.store, "first", {**self.results["first"], "modelSha256": "0" * 64})
        self.assertIsNone(self.store.status("first")["modelId"])

    def test_same_size_damage_after_registration_prevents_download(self):
        self.confirm()
        validate_glb(self.file)
        with self.file.open("r+b") as out:
            out.write(b"FAIL")
        with self.assertRaises(JobError) as raised:
            self.store.model_path("first", "room")
        self.assertEqual(raised.exception.error["code"], "damaged_model")
