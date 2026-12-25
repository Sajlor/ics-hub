"""Synthetic calendars and mock SFTP: never contact a real web host."""
import asyncio
import base64
from contextlib import contextmanager
import errno
from hashlib import sha256
import io
import sqlite3

import httpx
import pytest
from fastapi.testclient import TestClient
from icalendar import Calendar

from icshub.app import create_app
from icshub.publish import HostKeyMismatch, PinPolicy, Publisher
from icshub.store import Store
from test_hub import AUTH, WRITE, event, feed


class Remote:
    def __init__(self):
        self.files = {}
        self.offline = False
        self.fail_rename = False
        self.writes = 0

    @contextmanager
    def connect(self, cfg):
        if self.offline:
            raise OSError("details should never be returned")
        yield self

    @contextmanager
    def open(self, path, mode):
        if mode == "rb":
            yield io.BytesIO(self.files[path])
        else:
            f = io.BytesIO()
            yield f
            self.files[path] = f.getvalue()
            self.writes += 1

    def remove(self, path):
        if path not in self.files:
            raise FileNotFoundError(errno.ENOENT, "absent")
        del self.files[path]

    def posix_rename(self, src, dest):
        if self.fail_rename:
            raise OSError("failure concerning " + dest)
        self.files[dest] = self.files.pop(src)


SETTINGS = dict(host="sftp.example.test", port=22, username="synthetic-user",
                password="synthetic-password", host_key="SHA256:" + "A" * 43,
                remote_dir="/web/calendar", public_base_url="https://ics.example.test/calendar",
                interval=30, enabled=False, hosting_ready=False)


def test_publishing_lifecycle(tmp_path):
    remote = Remote()
    remote.files["/web/calendar/unrelated.txt"] = b"keep"
    current = [feed(event("a"), event("b"))]
    upstream = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda req: httpx.Response(200, content=current[0])))
    app = create_app(tmp_path / "hub.db", *AUTH, schedule=False, client=upstream,
                     publisher_connection=remote.connect)
    with TestClient(app, base_url="https://testserver") as c:
        def get(path):
            return c.get("/api/" + path, auth=AUTH).json()

        def mut(path, method="POST", data=None):
            return c.request(method, "/api/" + path, auth=AUTH, headers=WRITE, json=data)

        def save(**changes):
            return mut("sftp", "PUT", {**SETTINGS, **changes})

        def publish():
            return mut("sftp/publish").json()

        assert c.get("/api/sftp").status_code == 401
        assert c.post("/api/sftp/test", auth=AUTH).status_code == 403
        assert get("sftp")["enabled"] == 0
        assert save(enabled=True, hosting_ready=True).status_code == 400
        assert save(host_key="wrong").status_code == 422
        assert save(remote_dir="/../calendar").status_code == 422
        assert save(public_base_url="http://example.test/calendar").status_code == 422
        assert save().status_code == 200
        assert "password" not in get("sftp") and get("sftp")["password_saved"]
        assert SETTINGS["password"] not in str(get("status"))
        assert mut("sftp/test").json()["ok"]
        assert set(remote.files) == {"/web/calendar/unrelated.txt"}
        assert save(password="", enabled=True, hosting_ready=False).status_code == 400
        assert save(password="", enabled=True, hosting_ready=True).status_code == 200

        sid = mut("sources", data={"name":"Test","url":"https://upstream.test/feed"}).json()["id"]
        assert mut("sync").status_code == 200
        # Default configuration must not send any data.
        assert publish()["ok"] and len(remote.files) == 1
        oid = mut("outputs", data={"name":"Public test", "source_ids":[sid],
                                   "external_enabled":True}).json()["id"]
        assert publish()["ok"]
        out = next(o for o in get("status")["outputs"] if o["id"] == oid)
        assert out["external_url"] and out["token"] not in out["external_url"]
        assert "external_token" not in out
        path = "/web/calendar/" + out["external_url"].rsplit("/", 1)[-1]
        assert len(Calendar.from_ical(remote.files[path]).walk("VEVENT")) == 2
        old = remote.files[path]
        writes = remote.writes
        assert app.state.publisher._publish()["ok"]
        assert remote.writes == writes
        # A normal scheduler pass is rate-limited but publishes changed snapshots.
        app.state.publisher.next_run = 0
        assert asyncio.run(app.state.publisher.run())["ok"]
        assert remote.writes == writes
        # Atomic replacement failure leaves the prior valid file in place.
        current[0] = feed(event("a", "Modified", sequence=1))
        assert mut("sync").status_code == 200
        remote.fail_rename = True
        result = publish()
        assert not result["ok"] and path not in result["message"]
        assert remote.files[path] == old
        assert not any(x.endswith(".part") for x in remote.files)
        remote.fail_rename = False
        assert publish()["ok"]
        events = Calendar.from_ical(remote.files[path]).walk("VEVENT")
        assert len(events) == 1 and str(events[0]["SUMMARY"]) == "Modified"
        # Revocation while offline is durable, including after process restart.
        remote.offline = True
        assert mut(f"outputs/{oid}/rotate").status_code == 200
        assert not publish()["ok"]
        assert get("sftp")["pending_revocations"] == 1
        assert path in remote.files
        assert save(host="different.test", password="new").status_code == 400
        remote.offline = False
        restarted = Publisher(Store(tmp_path / "hub.db"), remote.connect)
        assert restarted._publish()["ok"]
        assert path not in remote.files
        out2 = next(o for o in get("status")["outputs"] if o["id"] == oid)
        assert out2["external_url"] != out["external_url"]
        path2 = "/web/calendar/" + out2["external_url"].rsplit("/", 1)[-1]
        assert path2 in remote.files
        # Turning off global publication revokes old URLs and prevents re-use.
        assert save(password="", enabled=False, hosting_ready=True).status_code == 200
        assert publish()["ok"] and path2 not in remote.files
        assert get("sftp")["pending_revocations"] == 0
        assert save(password="", enabled=True, hosting_ready=True).status_code == 200
        assert publish()["ok"]
        out3 = next(o for o in get("status")["outputs"] if o["id"] == oid)
        assert out3["external_url"] != out2["external_url"]
        assert mut(f"outputs/{oid}", "PUT", {"name":"Public test", "source_ids":[sid],
                                                "external_enabled":False}).status_code == 200
        assert publish()["ok"]
        assert remote.files == {"/web/calendar/unrelated.txt": b"keep"}
        assert mut(f"outputs/{oid}", "PUT", {"name":"Public test", "source_ids":[sid],
                                                "external_enabled":True}).status_code == 200
        assert publish()["ok"]
        out4 = next(o for o in get("status")["outputs"] if o["id"] == oid)
        assert out4["external_url"] != out3["external_url"]
        assert mut(f"outputs/{oid}", "DELETE").status_code == 200
        assert publish()["ok"]
        assert remote.files == {"/web/calendar/unrelated.txt": b"keep"}
    asyncio.run(upstream.aclose())


def test_authentication_and_validation(tmp_path):
    app = create_app(tmp_path / "hub.db", *AUTH, schedule=False)
    with TestClient(app) as c:
        r = c.put("/api/sftp", auth=AUTH, headers=WRITE, json=SETTINGS)
        assert r.status_code == 400 and SETTINGS["password"] not in r.text
        r = c.put("/api/sftp", auth=AUTH, headers=WRITE,
                  json={**SETTINGS, "password": "do-not-echo" * 500})
        assert r.status_code == 422 and "do-not-echo" not in r.text


def test_host_key_pin():
    class Key:
        def asbytes(self):
            return b"synthetic-key"

    pin = "SHA256:" + base64.b64encode(sha256(Key().asbytes()).digest()).decode().rstrip("=")
    PinPolicy(pin).missing_host_key(None, "example.test", Key())
    with pytest.raises(HostKeyMismatch):
        PinPolicy(SETTINGS["host_key"]).missing_host_key(None, "example.test", Key())


def test_legacy_output_migration(tmp_path):
    dbpath = tmp_path / "old.db"
    with sqlite3.connect(dbpath) as db:
        db.execute("""CREATE TABLE outputs (id INTEGER PRIMARY KEY, name TEXT NOT NULL,
                   token TEXT NOT NULL UNIQUE, all_sources INTEGER NOT NULL DEFAULT 0)""")
        db.execute("INSERT INTO outputs VALUES (42,'Existing','old-local-token',1)")
    store = Store(dbpath)
    output = store.outputs()[0]
    assert output["id"] == 42 and output["token"] == "old-local-token"
    assert not output["external_enabled"] and output["external_token"] is None
    assert not store.sftp_config()["enabled"]
