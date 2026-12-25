"""Standalone packaging tests: no system changes or network access."""
import base64
import hashlib
import io
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

from tools.build_standalone import FILES, ROOT, build


REVISION = "a" * 40


class StandaloneTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)

    def test_standalone_package(self):
        installer = build(self.tmp / "installer.sh", REVISION)
        data = installer.read_bytes()
        text = data.decode("utf-8")
        encoded = text.split("<<'ICS_HUB_PAYLOAD'\n", 1)[1].split("\nICS_HUB_PAYLOAD\n", 1)[0]
        payload = base64.b64decode(encoded)
        self.assertIn(hashlib.sha256(payload).hexdigest(), text)
        with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
            self.assertEqual(archive.getnames(), list(FILES))
            for member in archive:
                self.assertTrue(member.isfile())
                self.assertEqual(archive.extractfile(member).read(),
                                 (ROOT / member.name).read_bytes())
        self.assertIn(REVISION, subprocess.check_output(
            ["bash", str(installer), "--version"], text=True))
        subprocess.run(["bash", "-n", str(installer)], check=True)
        subprocess.run(["bash", str(installer), "--check"], check=True)
        second = build(self.tmp / "second.sh", REVISION)
        self.assertEqual(second.read_bytes(), data)

    def test_standalone_rejects_corruption(self):
        installer = build(self.tmp / "installer.sh", REVISION)
        text = installer.read_text()
        marker = "<<'ICS_HUB_PAYLOAD'\n"
        start = text.index(marker) + len(marker)
        # A valid base64 character changes the decoded payload, not the shell.
        changed = "B" if text[start] == "A" else "A"
        installer.write_text(text[:start] + changed + text[start + 1:])
        result = subprocess.run(["bash", str(installer), "--check"],
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("checksum failed", result.stderr)
