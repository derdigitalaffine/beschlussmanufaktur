"""Regression tests for the mounted-volume pack preflight (no Docker required)."""
import importlib.util
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import uuid
from unittest import TestCase

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "volume_stream.py"


def load_tool():
    spec = importlib.util.spec_from_file_location("volume_stream_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class VolumePackTests(TestCase):
    def test_missing_source_cli_fails_before_emitting_tar(self):
        missing = "/backup/absent-test-" + uuid.uuid4().hex
        result = subprocess.run([sys.executable, str(SCRIPT), "pack", missing],
                                capture_output=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"Quellvolume", result.stderr)

    def test_outside_root_cli_still_refused(self):
        result = subprocess.run([sys.executable, str(SCRIPT), "pack", "/tmp"],
                                capture_output=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"Volume", result.stderr)

    def test_missing_and_file_sources_fail_before_emitting_tar(self):
        tool = load_tool()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            existing_file = root / "file"
            existing_file.write_bytes(b"synthetic")
            for invalid in (root / "absent", existing_file):
                with self.subTest(source=invalid.name):
                    output = io.BytesIO()
                    with self.assertRaisesRegex(SystemExit, "Quellvolume"):
                        tool.pack(invalid, output)
                    self.assertEqual(output.getvalue(), b"")
            self.assertEqual(existing_file.read_bytes(), b"synthetic")

    def test_empty_directory_and_nested_files_still_pack(self):
        tool = load_tool()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = io.BytesIO()
            tool.pack(root, output)
            with tarfile.open(fileobj=io.BytesIO(output.getvalue())) as archive:
                self.assertEqual(archive.getnames(), [])
            (root / "nested").mkdir()
            (root / "nested" / "document").write_bytes(b"synthetic bytes")
            (root / "top").write_bytes(b"top")
            output = io.BytesIO()
            tool.pack(root, output)
            with tarfile.open(fileobj=io.BytesIO(output.getvalue())) as archive:
                self.assertEqual(set(archive.getnames()), {"nested/document", "top"})
                self.assertEqual(archive.extractfile("nested/document").read(), b"synthetic bytes")
                self.assertEqual(archive.extractfile("top").read(), b"top")

    def test_symlink_remains_rejected(self):
        tool = load_tool()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "file").write_bytes(b"synthetic")
            (root / "link").symlink_to(root / "file")
            with self.assertRaisesRegex(SystemExit, "Symlinks"):
                tool.pack(root, io.BytesIO())
