"""SQLite storage; snapshots and sync results are committed atomically."""
from contextlib import contextmanager
import secrets
import sqlite3
import time
from pathlib import Path


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS sources (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
                    url TEXT NOT NULL, prefix TEXT NOT NULL DEFAULT '',
                    interval INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
                    revision INTEGER NOT NULL DEFAULT 0, snapshot BLOB,
                    etag TEXT, modified TEXT, event_count INTEGER NOT NULL DEFAULT 0,
                    last_attempt REAL, last_success REAL, error TEXT
                );
                CREATE TABLE IF NOT EXISTS outputs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
                    token TEXT NOT NULL UNIQUE, all_sources INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS output_sources (
                    output_id INTEGER REFERENCES outputs(id) ON DELETE CASCADE,
                    source_id INTEGER REFERENCES sources(id) ON DELETE CASCADE,
                    PRIMARY KEY(output_id, source_id)
                );
                CREATE TABLE IF NOT EXISTS logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL,
                    source TEXT NOT NULL, status TEXT NOT NULL, message TEXT NOT NULL,
                    added INTEGER DEFAULT 0, updated INTEGER DEFAULT 0, removed INTEGER DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS admin_auth (
                    id INTEGER PRIMARY KEY CHECK(id=1), salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sftp_config (
                    id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL DEFAULT 0,
                    host TEXT NOT NULL DEFAULT '', port INTEGER NOT NULL DEFAULT 22,
                    username TEXT NOT NULL DEFAULT '', password TEXT NOT NULL DEFAULT '',
                    host_key TEXT NOT NULL DEFAULT '', remote_dir TEXT NOT NULL DEFAULT '',
                    public_base_url TEXT NOT NULL DEFAULT '',
                    interval INTEGER NOT NULL DEFAULT 30, hosting_ready INTEGER NOT NULL DEFAULT 0,
                    tested_at REAL, last_attempt REAL, last_success REAL, error TEXT
                );
                CREATE TABLE IF NOT EXISTS sftp_files (
                    token TEXT PRIMARY KEY, digest TEXT, published_at REAL
                );
                INSERT OR IGNORE INTO sftp_config(id) VALUES(1);
            """)
            source_columns = {row["name"] for row in db.execute("PRAGMA table_info(sources)")}
            if "all_day" not in source_columns:
                db.execute("ALTER TABLE sources ADD COLUMN all_day INTEGER NOT NULL DEFAULT 0")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(outputs)")}
            if "external_enabled" not in columns:
                db.execute("ALTER TABLE outputs ADD COLUMN external_enabled INTEGER NOT NULL DEFAULT 0")
            if "external_token" not in columns:
                db.execute("ALTER TABLE outputs ADD COLUMN external_token TEXT")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS external_token_unique ON outputs(external_token)")
            if not db.execute("SELECT id FROM outputs WHERE all_sources=1").fetchone():
                db.execute("INSERT INTO outputs(name,token,all_sources) VALUES (?,?,1)",
                           ("Merged calendar", secrets.token_urlsafe(32)))
        self.path.chmod(0o600)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def admin_auth(self):
        with self.connect() as db:
            row = db.execute("SELECT salt,password_hash FROM admin_auth WHERE id=1").fetchone()
            return tuple(row) if row else None

    def set_admin_auth(self, salt, password_hash):
        with self.connect() as db:
            db.execute("""INSERT INTO admin_auth(id,salt,password_hash) VALUES(1,?,?)
                ON CONFLICT(id) DO UPDATE SET salt=excluded.salt,password_hash=excluded.password_hash""",
                (salt, password_hash))

    def sources(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                """SELECT id,name,url,prefix,interval,enabled,all_day,last_attempt,last_success,
                event_count,error FROM sources ORDER BY id""")]

    def source(self, sid):
        with self.connect() as db:
            row = db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
            return dict(row) if row else None

    def save_source(self, values, sid=None):
        data = (values.name, values.url, values.prefix, values.interval, int(values.enabled))
        with self.connect() as db:
            if sid is None:
                return db.execute("""INSERT INTO sources(name,url,prefix,interval,enabled,all_day)
                    VALUES (?,?,?,?,?,?)""", (*data, int(bool(values.all_day)))).lastrowid
            row = db.execute("SELECT url FROM sources WHERE id=?", (sid,)).fetchone()
            if not row:
                return None
            if row["url"] != values.url:
                db.execute("""UPDATE sources SET snapshot=NULL,etag=NULL,modified=NULL,
                    event_count=0,last_attempt=NULL,last_success=NULL,error=NULL WHERE id=?""", (sid,))
            db.execute("""UPDATE sources SET name=?,url=?,prefix=?,interval=?,enabled=?,
                all_day=COALESCE(?,all_day),revision=revision+1 WHERE id=?""",
                (*data, values.all_day, sid))
            return sid

    def delete_source(self, sid):
        with self.connect() as db:
            return bool(db.execute("DELETE FROM sources WHERE id=?", (sid,)).rowcount)

    def complete_sync(self, source, status, message, counts=None, **changes):
        counts = counts or {}
        with self.connect() as db:
            fields = {"last_attempt": time.time(), **changes}
            assignments = ", ".join(f"{key}=?" for key in fields)
            cursor = db.execute(f"UPDATE sources SET {assignments} WHERE id=? AND revision=?",
                                (*fields.values(), source["id"], source["revision"]))
            if not cursor.rowcount:
                return False
            db.execute("""INSERT INTO logs(ts,source,status,message,added,updated,removed)
                VALUES (?,?,?,?,?,?,?)""", (time.time(), source["name"], status, message,
                  counts.get("added", 0), counts.get("updated", 0), counts.get("removed", 0)))
            db.execute("DELETE FROM logs WHERE id NOT IN (SELECT id FROM logs ORDER BY id DESC LIMIT 500)")
            return True

    def outputs(self):
        with self.connect() as db:
            rows = []
            for row in db.execute("SELECT * FROM outputs ORDER BY id"):
                x = dict(row)
                x["source_ids"] = [s[0] for s in db.execute(
                    "SELECT source_id FROM output_sources WHERE output_id=? ORDER BY source_id", (row["id"],))]
                rows.append(x)
            return rows

    def save_output(self, values, oid=None):
        with self.connect() as db:
            if oid is not None:
                row = db.execute("SELECT all_sources FROM outputs WHERE id=?", (oid,)).fetchone()
                if not row:
                    return None
                if row["all_sources"]:
                    db.execute("UPDATE outputs SET name=? WHERE id=?", (values.name, oid))
                    self._set_external(db, oid, values.external_enabled)
                    return oid
            if not all(db.execute("SELECT id FROM sources WHERE id=?", (sid,)).fetchone()
                       for sid in set(values.source_ids)):
                raise ValueError("Unknown source")
            if oid is None:
                oid = db.execute("INSERT INTO outputs(name,token) VALUES (?,?)",
                                 (values.name, secrets.token_urlsafe(32))).lastrowid
            else:
                db.execute("UPDATE outputs SET name=? WHERE id=?", (values.name, oid))
                db.execute("DELETE FROM output_sources WHERE output_id=?", (oid,))
            db.executemany("INSERT INTO output_sources VALUES (?,?)",
                           [(oid, sid) for sid in set(values.source_ids)])
            self._set_external(db, oid, values.external_enabled)
            return oid

    @staticmethod
    def _set_external(db, oid, enabled):
        if enabled is None:
            return
        row = db.execute("SELECT external_enabled,external_token FROM outputs WHERE id=?", (oid,)).fetchone()
        token = (row["external_token"] or secrets.token_urlsafe(32)) if enabled else None
        db.execute("UPDATE outputs SET external_enabled=?,external_token=? WHERE id=?",
                   (int(enabled), token, oid))

    def delete_output(self, oid):
        with self.connect() as db:
            return bool(db.execute("DELETE FROM outputs WHERE id=? AND all_sources=0", (oid,)).rowcount)

    def rotate_token(self, oid):
        with self.connect() as db:
            return bool(db.execute("""UPDATE outputs SET token=?,
                external_token=CASE WHEN external_enabled=1 THEN ? ELSE NULL END WHERE id=?""",
                (secrets.token_urlsafe(32), secrets.token_urlsafe(32), oid)).rowcount)

    def output_data(self, *, token=None, oid=None):
        with self.connect() as db:
            row = db.execute("SELECT * FROM outputs WHERE " + ("token=?" if token is not None else "id=?"),
                             (token if token is not None else oid,)).fetchone()
            if not row:
                return None
            sources = db.execute("""SELECT id,prefix,snapshot,all_day FROM sources
                WHERE enabled=1 AND snapshot IS NOT NULL AND (? OR id IN
                (SELECT source_id FROM output_sources WHERE output_id=?)) ORDER BY id""",
                (row["all_sources"], row["id"])).fetchall()
            return dict(row), [tuple(source) for source in sources]

    def logs(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM logs ORDER BY id DESC LIMIT 100")]

    def sftp_config(self):
        with self.connect() as db:
            return dict(db.execute("SELECT * FROM sftp_config WHERE id=1").fetchone())

    def save_sftp_config(self, values):
        """Do not abandon old files, or send an old password to a new endpoint."""
        with self.connect() as db:
            old = dict(db.execute("SELECT * FROM sftp_config WHERE id=1").fetchone())
            data = values.model_dump()
            destination = ("host", "port", "username", "remote_dir", "public_base_url")
            changed_destination = any(data[k] != old[k] for k in destination)
            if changed_destination and db.execute("SELECT 1 FROM sftp_files LIMIT 1").fetchone():
                raise ValueError("Disable external publishing and complete remote cleanup before changing destination.")
            if not data["password"]:
                data["password"] = "" if changed_destination else old["password"]
            if not data["password"]:
                raise ValueError("Set the SFTP password before saving configuration.")
            changed_connection = changed_destination or any(
                data[k] != old[k] for k in ("password", "host_key"))
            tested = None if changed_connection else old["tested_at"]
            if data["enabled"] and (not tested or not data["hosting_ready"]):
                raise ValueError("Save disabled settings, test the connection, and confirm HTTPS hosting safeguards before enabling.")
            if old["enabled"] and not data["enabled"]:
                # Never reuse an external URL after globally disabling publishing.
                for row in db.execute("SELECT id FROM outputs WHERE external_enabled=1").fetchall():
                    db.execute("UPDATE outputs SET external_token=? WHERE id=?",
                               (secrets.token_urlsafe(32), row["id"]))
            db.execute("""UPDATE sftp_config SET enabled=?,host=?,port=?,username=?,password=?,
                host_key=?,remote_dir=?,public_base_url=?,interval=?,hosting_ready=?,tested_at=?,
                error=? WHERE id=1""", (*[data[k] for k in
                ("enabled","host","port","username","password","host_key","remote_dir",
                 "public_base_url","interval","hosting_ready")], tested, old["error"]))

    def sftp_test_result(self, ok):
        with self.connect() as db:
            db.execute("UPDATE sftp_config SET tested_at=? WHERE id=1",
                       (time.time() if ok else None,))

    def sftp_files(self):
        with self.connect() as db:
            return {r["token"]: dict(r) for r in db.execute("SELECT * FROM sftp_files")}

    def sftp_track(self, token):
        # Journal intent BEFORE uploading; a process crash can never orphan an untracked feed.
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO sftp_files(token) VALUES(?)", (token,))

    def sftp_published(self, token, digest):
        with self.connect() as db:
            db.execute("UPDATE sftp_files SET digest=?,published_at=? WHERE token=?",
                       (digest, time.time(), token))

    def sftp_forget(self, token):
        with self.connect() as db:
            db.execute("DELETE FROM sftp_files WHERE token=?", (token,))

    def sftp_result(self, error=None):
        with self.connect() as db:
            now = time.time()
            db.execute("""UPDATE sftp_config SET last_attempt=?,error=?,
                last_success=CASE WHEN ? IS NULL THEN ? ELSE last_success END WHERE id=1""",
                (now, error, error, now))
