"""Standalone packaging tests: no system changes or network access."""
import base64
import hashlib
import io
import os
import socket
import sys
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
        self.assertIn("--set-password", subprocess.check_output(["bash", str(installer), "--help"], text=True))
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

    def test_virtualenv_permissions_under_restrictive_umask(self):
        """Use the real installer function on an empty requirements file; no network."""
        venv = self.tmp / "venv"
        req = self.tmp / "empty-requirements.txt"
        req.write_text("")
        env = {**os.environ, "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INDEX": "1"}
        # Simulate the broken environment from v1.3.0.
        subprocess.run(["bash", "-c", 'umask 077; python3 -m venv "$1"', "bash", str(venv)], check=True, env=env)
        self.assertEqual(venv.stat().st_mode & 0o777, 0o700)
        # Invoke the actual v1.3.1 installer function under the same umask.
        command = ["bash", "-c", 'umask 077; source "$1"; prepare_venv "$2" "$3"', "bash", str(ROOT / "install.sh"), str(venv), str(req)]
        subprocess.run(command, check=True, env=env)
        self.assertEqual(venv.stat().st_mode & 0o777, 0o755)
        self.assertEqual((venv / "bin").stat().st_mode & 0o777, 0o755)
        for path in venv.rglob("*"):
            if path.is_symlink():
                continue
            mode = path.stat().st_mode
            self.assertTrue(mode & 0o004, f"Unreadable runtime file: {path}")
            self.assertFalse(mode & 0o022, f"Non-owner-writable runtime file: {path}")
            if path.is_dir():
                self.assertTrue(mode & 0o001, f"Untraversable runtime directory: {path}")
        fresh = self.tmp / "fresh"
        command[-2] = str(fresh)
        subprocess.run(command, check=True, env=env)
        self.assertEqual(fresh.stat().st_mode & 0o777, 0o755)
        self.assertEqual((fresh / "bin").stat().st_mode & 0o777, 0o755)

    def test_startup_health_check_custom_port(self):
        """Probe a real local HTTP endpoint using a simulated systemd MainPID."""
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        server_code = """
import http.server, os
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == '/healthz' else 404)
        self.end_headers()
        self.wfile.write(b'{"status":"ok","version":"1.3.1"}')
s = http.server.HTTPServer(('127.0.0.1', int(os.environ['ICS_HUB_PORT'])), Handler)
print('ready', flush=True)
s.serve_forever()
"""
        env = {**os.environ, "ICS_HUB_PORT": str(port), "ICS_HUB_HOST": "0.0.0.0"}
        server = subprocess.Popen([sys.executable, "-c", server_code], env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(server.stdout.readline().strip(), "ready")
            shim = self.tmp / "systemctl"
            shim.write_text(f"#!/usr/bin/env bash\nprintf '%s\\n' {server.pid}\n")
            shim.chmod(0o755)
            result = subprocess.run(["bash", "-c", 'source "$1"; wait_for_health 1.3.1', "bash", str(ROOT / "install.sh")],
                                    env={**env, "PATH":str(self.tmp)+os.pathsep+env["PATH"]},
                                    check=True, capture_output=True, text=True, timeout=10)
            self.assertIn("ICS Hub 1.3.1 health check passed.", result.stdout)
        finally:
            server.terminate()
            server.communicate(timeout=5)
