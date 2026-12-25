"""One-time local bootstrap and persistent hashed administrator credentials."""
import argparse
import getpass
import hashlib
import hmac
import os
import re
import tempfile
import secrets
import threading

from .store import Store

BOOTSTRAP_PASSWORD = "Sajl0r"
ITERATIONS = 600_000
SETUP_CODE_RE = re.compile(r"[A-F0-9]{20}\Z")


def setup_code_path(store):
    return store.path.parent / "setup-code"


def load_or_create_setup_code(store):
    path = setup_code_path(store)
    try:
        existing = path.read_text().strip()
        if SETUP_CODE_RE.fullmatch(existing):
            path.chmod(0o600)
            return existing
    except FileNotFoundError:
        pass
    code = secrets.token_hex(10).upper()
    fd, name = tempfile.mkstemp(prefix=".setup-code-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as file:
            file.write(code + "\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)
    return code


def validate_password(value):
    if not 12 <= len(value) <= 256:
        raise ValueError("Choose a password with 12–256 characters.")
    if not value.isascii() or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("Use printable ASCII characters for the web login.")
    if value == BOOTSTRAP_PASSWORD:
        raise ValueError("Choose a different password from the initial password.")


def derive(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)


def save_password(store, password):
    validate_password(password)
    salt = secrets.token_bytes(32)
    store.set_admin_auth(salt, derive(password, salt))
    # The committed password hash makes the setup code unusable even if
    # cleanup is interrupted. Never retain the code after successful setup.
    try:
        setup_code_path(store).unlink(missing_ok=True)
    except OSError:
        pass


class AdminAuth:
    def __init__(self, store, username, initial_password, bootstrap=False, lan_setup=False):
        self.store = store
        self.username = username
        self.initial_password = initial_password
        self.bootstrap = bool(bootstrap and username == "admin" and initial_password == BOOTSTRAP_PASSWORD)
        # Stored password takes precedence over obsolete bootstrap/env credentials.
        if not store.admin_auth() and not self.bootstrap and len(initial_password) < 12:
            raise RuntimeError("Set a strong administrator password or enable local bootstrap.")
        self.lock = threading.RLock()
        # Avoid expensive PBKDF2 on every successful HTTP Basic request on a Pi.
        # The cache is process-local, keyed using a random secret and invalidated
        # whenever the stored password hash changes (including OS-local reset).
        self.lan_setup = bool(lan_setup and self.bootstrap)
        self.setup_code = load_or_create_setup_code(store) if self.lan_setup and self.pending() else None
        self.cache_key = secrets.token_bytes(32)
        self.cached = None

    def pending(self):
        return self.bootstrap and self.store.admin_auth() is None

    def code_pending(self):
        return self.lan_setup and self.pending()

    def complete_setup(self, code, new_password):
        with self.lock:
            normalized = code.strip().replace("-", "").upper()
            if not self.code_pending() or not self.setup_code or not SETUP_CODE_RE.fullmatch(normalized) or not secrets.compare_digest(normalized, self.setup_code):
                raise ValueError("Invalid or expired setup code.")
            save_password(self.store, new_password)
            self.setup_code = None
            self.cached = None

    def verify(self, username, password):
        if len(password) > 1024:
            return False
        with self.lock:
            if not secrets.compare_digest(username.encode(), self.username.encode()):
                return False
            row = self.store.admin_auth()
            if row is None:
                if self.lan_setup:
                    return False
                return secrets.compare_digest(password.encode(), self.initial_password.encode())
            salt, expected = row
            token = hmac.digest(self.cache_key, password.encode(), "sha256")
            if self.cached and self.cached[0] == expected and hmac.compare_digest(self.cached[1], token):
                return True
            if hmac.compare_digest(derive(password, salt), expected):
                self.cached = (expected, token)
                return True
            return False

    def change(self, username, old, new):
        with self.lock:
            if not self.verify(username, old):
                raise ValueError("Current password is incorrect.")
            save_password(self.store, new)
            self.cached = None


def main():
    parser = argparse.ArgumentParser(description="Reset ICS Hub admin password from a trusted local shell")
    parser.add_argument("--db", required=True, help="ICS Hub database file")
    args = parser.parse_args()
    password = getpass.getpass("New administrator password: ")
    if password != getpass.getpass("Confirm new password: "):
        parser.error("Passwords do not match")
    try:
        save_password(Store(args.db), password)
    except ValueError as exc:
        parser.error(str(exc))
    print("Administrator password changed. Log in using your existing username.")


if __name__ == "__main__":
    main()
