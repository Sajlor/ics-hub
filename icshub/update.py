"""Opt-in application-only updates from the public ICS Hub distribution.

The updater runs as the existing unprivileged service account. No sudo,
shell script execution, pip install, or root-level service changes.
"""
import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import sys
import tempfile
import time

import httpx

from . import __version__

BASE_URL = "https://raw.githubusercontent.com/Sajlor/ics-hub/"
MANIFEST = BASE_URL + "main/releases/latest.json"
VERSION_RE = re.compile(r"(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\Z")
FILE_RE = re.compile(r"icshub/(?:[a-z][a-z0-9_]*\.py|__[a-z_]+__\.py|static/[a-zA-Z0-9][a-zA-Z0-9_.-]*\.(?:html|css|js|svg|png))\Z")
HEX = re.compile(r"[a-f0-9]{64}\Z")
REV = re.compile(r"[a-f0-9]{40}\Z")
MAX_FILE = 2 * 1024 * 1024
MAX_TOTAL = 12 * 1024 * 1024
REQUIRED = {"icshub/__init__.py", "icshub/__main__.py", "icshub/app.py",
            "icshub/store.py", "icshub/update.py", "icshub/static/index.html",
            "icshub/static/app.js", "icshub/static/style.css"}


def version_tuple(value):
    if not isinstance(value, str) or not VERSION_RE.fullmatch(value):
        raise ValueError("Invalid release version")
    return tuple(map(int, value.split(".")))


def installed_version(root):
    match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']',
                      (root / "icshub/__init__.py").read_text(), re.M)
    if not match:
        raise ValueError("Missing version")
    version_tuple(match[1])
    return match[1]


def read_state(directory):
    try:
        value = json.loads((directory / "state.json").read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def write_state(directory, value):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".state-", dir=directory)
    try:
        with os.fdopen(fd, "w") as file:
            json.dump(value, file)
            file.flush()
            os.fsync(file.fileno())
        os.replace(name, directory / "state.json")
    finally:
        if os.path.exists(name):
            os.unlink(name)


def candidate(directory, version, base):
    try:
        if version_tuple(version) <= version_tuple(base):
            return None
        root = directory / "releases" / version
        if root.is_symlink() or installed_version(root) != version:
            return None
        return root
    except (OSError, ValueError, UnicodeError):
        return None


def select_runtime(base, directory):
    """Stable launcher selection. An unconfirmed boot rolls back to the last good app."""
    base_version = installed_version(base)
    state = read_state(directory)
    if state.get("trying"):
        state["result"] = "New application did not complete startup; previous application restored."
        state.pop("trying", None)
        state.pop("pending", None)
    active = candidate(directory, state.get("active"), base_version)
    current = installed_version(active) if active else base_version
    pending = candidate(directory, state.get("pending"), current)
    if pending:
        state["trying"] = state.pop("pending")
        state["result"] = "Starting downloaded update."
        selected = pending
    else:
        state.pop("pending", None)
        if not active:
            state.pop("active", None)
        selected = active or base
    write_state(directory, state)
    return selected, state.get("trying")


def launch():
    # The systemd unit is root-owned, but executes this launcher as icshub.
    base = Path(__file__).resolve().parents[1]
    directory = Path(os.environ["ICS_HUB_UPDATE_DIR"])
    selected, trial = select_runtime(base, directory)
    os.chdir(selected)
    os.environ.pop("ICS_HUB_TRIAL_VERSION", None)
    if trial:
        os.environ["ICS_HUB_TRIAL_VERSION"] = trial
    os.execv(sys.executable, [sys.executable, "-m", "icshub"])


def validate_manifest(raw):
    try:
        data = json.loads(raw)
        version_tuple(data["version"])
        if not REV.fullmatch(data["revision"]) or not HEX.fullmatch(data["compatibility"]):
            raise ValueError
        files = data["files"]
        if not isinstance(files, dict) or not REQUIRED <= set(files) or len(files) > 100:
            raise ValueError
        if any(not FILE_RE.fullmatch(p) or ".." in p or not HEX.fullmatch(h)
               for p, h in files.items()):
            raise ValueError
        return data
    except (ValueError, KeyError, TypeError, UnicodeError, AttributeError) as exc:
        raise ValueError("Invalid release manifest; nothing installed.") from exc


class UpdateManager:
    def __init__(self, store, directory=None, fingerprint=None, client=None, restart=None,
                 current=__version__):
        self.store = store
        value = directory or os.environ.get("ICS_HUB_UPDATE_DIR")
        self.directory = Path(value) if value else None
        self.fingerprint = fingerprint
        if self.fingerprint is None and self.directory:
            try:
                self.fingerprint = Path("/opt/ics-hub/install-fingerprint").read_text().strip()
            except OSError:
                self.fingerprint = None
        self.current = current
        self.client = client
        self.restart = restart or (lambda: os.kill(os.getpid(), signal.SIGTERM))
        self.lock = asyncio.Lock()
        self.available = None
        self.checked_at = None
        self.message = "No update check performed."

    def status(self):
        state = read_state(self.directory) if self.directory else {}
        available = self.available
        newer = bool(available and version_tuple(available["version"]) > version_tuple(self.current))
        compatible = bool(newer and self.directory and self.fingerprint and
                          available["compatibility"] == self.fingerprint)
        return {"current": self.current, "available": available["version"] if available else None,
                "revision": available["revision"] if newer else None,
                "update_available": newer, "can_install": compatible and not state.get("pending"),
                "managed": bool(self.directory and self.fingerprint), "checked_at": self.checked_at,
                "busy": self.lock.locked(), "message": self.message,
                "last_result": state.get("result"), "pending": state.get("pending")}

    async def download(self, url, maximum):
        async def get(client):
            async with client.stream("GET", url, headers={"Accept": "*/*"}) as response:
                response.raise_for_status()
                result = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=65536):
                    result.extend(chunk)
                    if len(result) > maximum:
                        raise ValueError("Release download exceeds size limit.")
                return bytes(result)
        if self.client:
            return await asyncio.wait_for(get(self.client), 30)
        async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as client:
            return await asyncio.wait_for(get(client), 30)

    async def _check(self):
        self.checked_at = time.time()
        self.available = None
        try:
            self.available = validate_manifest(await self.download(MANIFEST, 128 * 1024))
            newer = version_tuple(self.available["version"]) > version_tuple(self.current)
            if not newer:
                self.message = "Your installation is up to date."
            elif not self.directory or self.available["compatibility"] != self.fingerprint:
                self.message = "New version available. Use the standalone installer for this release."
            else:
                self.message = "New application update available."
            return self.available
        except (httpx.HTTPError, asyncio.TimeoutError, ValueError) as exc:
            self.message = str(exc) if isinstance(exc, ValueError) else "Could not reach the public release manifest."
            return None

    async def check(self):
        async with self.lock:
            await self._check()
        return self.status()

    def backup(self, directory, version):
        # SQLite's backup API captures a consistent copy including WAL changes.
        path = directory / ("backup-before-" + version + ".db")
        fd, tmp = tempfile.mkstemp(prefix=".backup-", dir=directory)
        os.close(fd)
        try:
            with sqlite3.connect(tmp) as target, self.store.connect() as source:
                source.backup(target)
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    async def stage(self, version, revision):
        async with self.lock:
            release = await self._check()
            if (not release or release["version"] != version or release["revision"] != revision or
                    version_tuple(version) <= version_tuple(self.current)):
                raise ValueError("Release changed or is not newer. Check for updates again.")
            if not self.directory or not self.fingerprint or release["compatibility"] != self.fingerprint:
                raise ValueError("This release requires the standalone installer.")
            state = read_state(self.directory)
            if state.get("pending") or state.get("trying"):
                raise ValueError("An update is already pending.")
            releases = self.directory / "releases"
            releases.mkdir(parents=True, mode=0o700, exist_ok=True)
            work = Path(tempfile.mkdtemp(prefix=".download-", dir=releases))
            total = 0
            try:
                for name, digest in release["files"].items():
                    data = await self.download(BASE_URL + revision + "/" + name, MAX_FILE)
                    total += len(data)
                    if total > MAX_TOTAL or sha256(data).hexdigest() != digest:
                        raise ValueError("Release file integrity check failed; nothing installed.")
                    destination = work / name
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(data)
                    if name.endswith(".py"):
                        compile(data, name, "exec")
                if installed_version(work) != version:
                    raise ValueError("Release application version does not match manifest.")
                # Never replace the active runtime. A previous unsuccessful
                # candidate for this version must be manually cleared/replaced
                # by using the standalone installer.
                destination = releases / version
                if destination.exists():
                    raise ValueError("A staged copy of this version already exists; use the standalone installer.")
                await asyncio.to_thread(self.backup, self.directory, version)
                os.replace(work, destination)
                state["pending"] = version
                state["result"] = "Update downloaded and verified; restarting application."
                write_state(self.directory, state)
                self.message = state["result"]
            except (httpx.HTTPError, asyncio.TimeoutError, OSError, SyntaxError) as exc:
                raise ValueError("Update download or staging failed; current application retained.") from exc
            finally:
                if work.exists():
                    shutil.rmtree(work)
        return self.status()

    def confirm_boot(self):
        if not self.directory:
            return
        trial = os.environ.get("ICS_HUB_TRIAL_VERSION")
        state = read_state(self.directory)
        if trial == self.current and state.get("trying") == trial:
            state["active"] = trial
            state.pop("trying", None)
            state["result"] = "Application update installed successfully."
            write_state(self.directory, state)
