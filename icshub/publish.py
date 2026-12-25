"""Opt-in static ICS publishing with pinned SFTP and durable remote cleanup."""
import asyncio
import base64
from contextlib import contextmanager, ExitStack, suppress
import errno
from hashlib import sha256
import hmac
import logging
import posixpath
import re
import secrets
import stat
import time
from urllib.parse import urlsplit

import paramiko
from pydantic import BaseModel, Field, field_validator

from .calendar import merge

TOKEN = re.compile(r"[A-Za-z0-9_-]{43}\Z")
FINGERPRINT = re.compile(r"SHA256:[A-Za-z0-9+/]{43}\Z")
MAX_PUBLISHED_BYTES = 32 * 1024 * 1024
logger = logging.getLogger(__name__)


class SFTPConfigInput(BaseModel):
    enabled: bool = False
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=22, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=256)
    password: str = Field(default="", max_length=4096, repr=False)
    host_key: str = Field(min_length=50, max_length=50)
    remote_dir: str = Field(min_length=1, max_length=1024)
    public_base_url: str = Field(min_length=1, max_length=2048)
    interval: int = Field(default=30, ge=15, le=3600)
    hosting_ready: bool = False

    @field_validator("host")
    @classmethod
    def host_name(cls, value):
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z0-9.:_-]+", value):
            raise ValueError("Enter a server hostname or IP address, not a URL")
        return value

    @field_validator("username")
    @classmethod
    def user_name(cls, value):
        value = value.strip()
        if not value or any(ord(c) < 32 for c in value):
            raise ValueError("Enter a valid SFTP username")
        return value

    @field_validator("host_key")
    @classmethod
    def pin(cls, value):
        if not FINGERPRINT.fullmatch(value):
            raise ValueError("Use the verified OpenSSH SHA256 host-key fingerprint")
        return value

    @field_validator("remote_dir")
    @classmethod
    def directory(cls, value):
        value = value.strip().rstrip("/")
        parts = value.lstrip("/").split("/")
        if not value or value.startswith("//") or not all(p not in ("", ".", "..") and
                               re.fullmatch(r"[A-Za-z0-9._-]+", p) for p in parts):
            raise ValueError("Use a dedicated remote directory without traversal or spaces")
        return value

    @field_validator("public_base_url")
    @classmethod
    def https_directory(cls, value):
        value = value.strip().rstrip("/")
        try:
            u = urlsplit(value)
            if (any(c.isspace() or ord(c) < 32 for c in value) or u.scheme != "https" or not u.hostname or u.username or u.password or
                    u.query or u.fragment or not u.path or
                    not re.fullmatch(r"/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", u.path)):
                raise ValueError
            _ = u.port
        except ValueError as exc:
            raise ValueError("Enter an HTTPS calendar directory URL (no credentials, query or fragment)") from exc
        return value


class HostKeyMismatch(Exception):
    pass


class PinPolicy(paramiko.MissingHostKeyPolicy):
    """Check the negotiated host key before the SSH client authenticates."""

    def __init__(self, expected):
        self.expected = expected

    def missing_host_key(self, client, hostname, key):
        digest = base64.b64encode(sha256(key.asbytes()).digest()).decode().rstrip("=")
        if not hmac.compare_digest("SHA256:" + digest, self.expected):
            raise HostKeyMismatch("SFTP server host key does not match verified fingerprint")


@contextmanager
def sftp_connection(cfg):
    """Use a fresh client with no system keys or automatic trust-on-first-use."""
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(PinPolicy(cfg["host_key"]))
    try:
        ssh.connect(cfg["host"], port=cfg["port"], username=cfg["username"],
                    password=cfg["password"], timeout=10, banner_timeout=15,
                    auth_timeout=15, channel_timeout=15,
                    allow_agent=False, look_for_keys=False)
        sftp = ssh.open_sftp()
        try:
            sftp.get_channel().settimeout(20)
            if not stat.S_ISDIR(sftp.stat(cfg["remote_dir"]).st_mode):
                raise OSError("Remote directory is not a directory")
            yield sftp
        finally:
            sftp.close()
    finally:
        ssh.close()


def remove_if_present(sftp, path):
    try:
        sftp.remove(path)
    except OSError as exc:
        if exc.errno != errno.ENOENT:
            raise


def remote_paths(directory, token):
    if not TOKEN.fullmatch(token):
        raise ValueError("Invalid generated publication token")
    return (posixpath.join(directory, token + ".ics"),
            posixpath.join(directory, ".ics-hub-" + token + ".part"))


def write_file(sftp, path, payload):
    with sftp.open(path, "wb") as file:
        file.write(payload)
        file.flush()


def publish_file(sftp, final, temp, payload):
    """Never use delete-then-rename: require server POSIX atomic replacement."""
    try:
        write_file(sftp, temp, payload)
        sftp.posix_rename(temp, final)
    except Exception:
        with suppress(Exception):
            remove_if_present(sftp, temp)
        raise


def safe_error(exc):
    # Exception strings may contain authentication details or tokenized paths.
    if isinstance(exc, HostKeyMismatch):
        return "SFTP host key mismatch — connection refused before authentication."
    if isinstance(exc, paramiko.AuthenticationException):
        return "SFTP authentication failed."
    return "SFTP connection or file operation failed. Check destination, permissions and atomic rename support."


class Publisher:
    def __init__(self, store, connection=sftp_connection):
        self.store = store
        self.connection = connection
        self.lock = asyncio.Lock()
        self.next_run = 0

    def _desired_tokens(self, cfg, outputs):
        return {o["external_token"] for o in outputs
                if cfg["enabled"] and o["external_enabled"] and o["external_token"]}

    def status(self, outputs=None):
        cfg = self.store.sftp_config()
        files = self.store.sftp_files()
        outputs = self.store.outputs() if outputs is None else outputs
        desired = self._desired_tokens(cfg, outputs)
        result = {k: v for k, v in cfg.items() if k != "password"}
        result.update(
            password_saved=bool(cfg["password"]),
            publishing=self.lock.locked(),
            pending_revocations=len(set(files) - desired),
            published_count=sum(t in files and bool(files[t]["digest"]) for t in desired),
            selected_count=sum(bool(o["external_enabled"]) for o in outputs))
        return result

    def output_status(self, outputs):
        cfg = self.store.sftp_config()
        files = self.store.sftp_files()
        result = []
        for output in outputs:
            o = dict(output)
            token = o.pop("external_token")
            remote = files.get(token) if token else None
            if cfg["enabled"] and o["external_enabled"] and remote and remote["digest"]:
                o["external_url"] = cfg["public_base_url"] + "/" + token + ".ics"
                o["external_published_at"] = remote["published_at"]
            else:
                o["external_url"] = None
                o["external_published_at"] = None
            result.append(o)
        return result

    def _test(self):
        cfg = self.store.sftp_config()
        if not all(cfg[k] for k in ("host", "username", "password", "host_key", "remote_dir")):
            return {"ok": False, "message": "Save the SFTP settings first."}
        # Only non-calendar synthetic data is transmitted during this test.
        prefix = posixpath.join(cfg["remote_dir"], ".ics-hub-test-" + secrets.token_urlsafe(16))
        a, b = prefix + ".part", prefix + ".target"
        try:
            with self.connection(cfg) as sftp:
                try:
                    write_file(sftp, a, b"new")
                    write_file(sftp, b, b"old")
                    sftp.posix_rename(a, b)
                    with sftp.open(b, "rb") as file:
                        if file.read() != b"new":
                            raise OSError("Atomic rename test failed")
                finally:
                    remove_if_present(sftp, a)
                    remove_if_present(sftp, b)
        except Exception as exc:
            self.store.sftp_test_result(False)
            return {"ok": False, "message": safe_error(exc)}
        self.store.sftp_test_result(True)
        return {"ok": True, "message": "SFTP authentication, write, atomic replace and cleanup verified."}

    async def test(self):
        async with self.lock:
            return await asyncio.to_thread(self._test)

    def _publish(self, force=False):
        cfg = self.store.sftp_config()
        outputs = self.store.outputs()
        files = self.store.sftp_files()
        desired = self._desired_tokens(cfg, outputs)
        stale = set(files) - desired
        # Deletions are journalled by the absence of the old token in the desired set.
        # They are processed even while automatic publishing is disabled.
        changed = False
        try:
            with ExitStack() as stack:
                sftp = None

                def connect():
                    nonlocal sftp
                    if sftp is None:
                        sftp = stack.enter_context(self.connection(cfg))
                    return sftp

                # Always revoke superseded URLs first, even if a selected output cannot merge.
                for token in sorted(stale):
                    final, temp = remote_paths(cfg["remote_dir"], token)
                    remove_if_present(connect(), final)
                    remove_if_present(connect(), temp)
                    self.store.sftp_forget(token)
                    changed = True
                for output in outputs:
                    token = output["external_token"]
                    if token not in desired:
                        continue
                    data = self.store.output_data(oid=output["id"])
                    if not data or data[0]["external_token"] != token or not data[0]["external_enabled"]:
                        continue
                    payload = merge(data[1], data[0]["name"]).to_ical()
                    if len(payload) > MAX_PUBLISHED_BYTES:
                        raise ValueError("Merged output exceeds publisher size limit")
                    digest = sha256(payload).hexdigest()
                    if not force and files.get(token) and files[token]["digest"] == digest:
                        continue
                    # Persist the new token before any remote write; after a crash,
                    # the subsequent worker can retry or revoke it.
                    self.store.sftp_track(token)
                    final, temp = remote_paths(cfg["remote_dir"], token)
                    publish_file(connect(), final, temp, payload)
                    self.store.sftp_published(token, digest)
                    changed = True
            if changed:
                self.store.sftp_result()
                return {"ok": True, "message": "External calendar publishing and cleanup completed."}
            if cfg["error"] and not desired and not stale:
                self.store.sftp_result()
            return {"ok": True, "message": "No external calendar changes."}
        except Exception as exc:
            error = ("Merged calendar exceeds the external publishing size limit."
                     if isinstance(exc, ValueError) and str(exc) == "Merged output exceeds publisher size limit"
                     else safe_error(exc))
            self.store.sftp_result(error)
            return {"ok": False, "message": error}

    async def run(self, force=False):
        async with self.lock:
            cfg = self.store.sftp_config()
            now = time.monotonic()
            if not force and now < self.next_run:
                return {"ok": True, "message": "Next publication check is scheduled."}
            self.next_run = now + cfg["interval"]
            return await asyncio.to_thread(self._publish, force)

    async def scheduler(self):
        while True:
            try:
                await self.run()
            except Exception:
                # Do not log exception details: they may include private URLs.
                logger.error("External publisher scheduler failed; will retry.")
            await asyncio.sleep(5)
