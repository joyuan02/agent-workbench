"""Deterministic adapter cleanup checks; no Docker daemon or Office required."""

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench.attachments import parser_doc
from workbench.attachments.parsers import ParseContext, ParserError


class DocCleanupChecks(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        source = self.root / "source.doc"
        source.write_bytes(bytes.fromhex("d0cf11e0a1b11ae1") + b"SYNTHETIC ONLY")
        self.original = source.read_bytes()
        self.ctx = ParseContext(source, source.name, {"_asset_dir": self.root / "assets"})
        self.commands = []
        self.processes = []

    def tearDown(self):
        self.directory.cleanup()

    def fake_process(self, _argv, **_kwargs):
        processes = self.processes

        class Process:
            stdout = io.BytesIO(b"")
            killed = False

            def poll(self):
                return -9 if self.killed else None

            def kill(self):
                self.killed = True

            def wait(self, timeout=None):
                return -9 if self.killed else 0

        process = Process()
        processes.append(process)
        return process

    def patches(self):
        from contextlib import ExitStack

        stack = ExitStack()
        stack.enter_context(
            patch.dict(
                "os.environ",
                {
                    "MAC_ATTACHMENT_DOC_IMAGE": "sha256:" + "a" * 64,
                    "MAC_ATTACHMENT_DOC_CONTAINER_NAME": "mac-doc-fixture-unit-cleanup",
                },
            )
        )
        stack.enter_context(
            patch.object(parser_doc, "resolve_docker_cli", return_value="fixture-docker")
        )
        stack.enter_context(
            patch.object(parser_doc.subprocess, "Popen", side_effect=self.fake_process)
        )
        stack.enter_context(
            patch.object(
                parser_doc.subprocess,
                "run",
                side_effect=lambda argv, **_kwargs: self.commands.append(argv),
            )
        )
        return stack

    def assert_cleanup(self):
        self.assertTrue(self.processes[0].killed)
        self.assertEqual(self.commands[-1][-3:], ["rm", "--force", "mac-doc-fixture-unit-cleanup"])
        self.assertEqual(self.ctx.path.read_bytes(), self.original)
        self.assertFalse(list(self.root.glob("doc-convert-*")))

    def test_deadline_kills_cli_and_removes_its_named_container(self):
        with self.patches(), patch.object(parser_doc.time, "monotonic", side_effect=[0, 106]):
            with self.assertRaises(ParserError) as raised:
                parser_doc.parse_doc(self.ctx)
        self.assertEqual(raised.exception.code, "legacy_doc_timeout")
        self.assert_cleanup()

    def test_interrupt_still_runs_container_cleanup(self):
        class InterruptedQueue:
            def __init__(self, **_kwargs):
                pass

            def put(self, _block, **_kwargs):
                pass

            def get(self, **_kwargs):
                raise KeyboardInterrupt("synthetic cancellation")

        with self.patches(), patch.object(parser_doc.queue, "Queue", InterruptedQueue):
            with self.assertRaises(KeyboardInterrupt):
                parser_doc.parse_doc(self.ctx)
        self.assert_cleanup()


if __name__ == "__main__":
    unittest.main()
