"""Negative safety checks for the optional live-Docker QA harness itself."""

import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "attachments_verify_doc.py"
SPEC = importlib.util.spec_from_file_location("attachment_doc_qa", SCRIPT)
QA = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(QA)


class DocHarnessChecks(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.qa = QA.DockerQA("not-a-real-docker", "sha256:" + "a" * 64, Path(self.directory.name))

    def tearDown(self):
        self.directory.cleanup()

    def test_daemon_error_does_not_count_as_container_absent(self):
        failed = subprocess.CompletedProcess([], 1, stdout=b"", stderr=b"synthetic daemon error")
        with patch.object(QA.subprocess, "run", return_value=failed):
            with self.assertRaises(RuntimeError):
                self.qa.inspect(self.qa.name("absence"))

    def test_name_collision_cannot_remove_foreign_container(self):
        name = self.qa.name("collision")
        state = {
            "Id": "foreign-id",
            "Config": {"Labels": {"mac.attachment.fixture": "another-run"}},
        }
        with (
            patch.object(self.qa, "inspect", return_value=state),
            patch.object(QA.subprocess, "run") as run,
        ):
            with self.assertRaises(RuntimeError):
                self.qa.cleanup(name)
        run.assert_not_called()

    def test_own_container_removed_by_verified_id(self):
        name = self.qa.name("owned")
        state = {
            "Id": "verified-owned-id",
            "Config": {"Labels": {"mac.attachment.fixture": self.qa.run_id}},
        }
        with (
            patch.object(self.qa, "inspect", return_value=state),
            patch.object(QA.subprocess, "run") as run,
        ):
            self.qa.cleanup(name)
        self.assertEqual(run.call_args.args[0][-3:], ["rm", "--force", "verified-owned-id"])


if __name__ == "__main__":
    unittest.main()
