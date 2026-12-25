"""Fresh setup, previous admin credentials, and unprivileged update lifecycle."""
import asyncio
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from icshub import __version__
from icshub.app import create_app
from icshub.auth import BOOTSTRAP_PASSWORD, save_password
from icshub.store import Store
from icshub.update import BASE_URL, MANIFEST, UpdateManager, read_state, select_runtime, write_state, validate_manifest
from tools.build_standalone import FILES, ROOT

AUTH = ("admin", "test-password-12345")
WRITE = {"X-ICS-Hub": "1"}
FIRST = ("admin", BOOTSTRAP_PASSWORD)
NEW = ("admin", "new-strong-test-password")


def test_forced_first_login_and_persistence(tmp_path):
    db = tmp_path / "hub.db"
    app = create_app(db, *FIRST, schedule=False, bootstrap=True)
    with TestClient(app, base_url="http://192.0.2.1:8080", client=("192.0.2.2", 1234)) as remote:
        response = remote.get("/", auth=FIRST)
        assert response.status_code == 403
        assert "Administrator setup required" in response.text
        assert "Raspberry Pi OS account" in response.text
        assert BOOTSTRAP_PASSWORD not in response.text
        assert remote.put("/api/auth/password", auth=FIRST, headers=WRITE,
                          json={"password": NEW[1]}).status_code == 403
    with TestClient(app, base_url="http://127.0.0.1:8080", client=("127.0.0.1", 1234)) as c:
        assert "First-time setup" in c.get("/", auth=FIRST).text
        assert c.get("/api/status", auth=FIRST).status_code == 403
        assert c.post("/api/sources", auth=FIRST, headers=WRITE,
                      json={"name":"Test","url":"https://example.test/a"}).status_code == 403
        assert c.get("/", auth=FIRST, headers={"X-Forwarded-For":"192.0.2.2"}).status_code == 403
        assert c.put("/api/auth/password", auth=FIRST, json={"password": NEW[1]}).status_code == 403
        assert c.put("/api/auth/password", auth=FIRST, headers=WRITE,
                     json={"password":BOOTSTRAP_PASSWORD}).status_code == 422
        assert c.put("/api/auth/password", auth=FIRST, headers=WRITE,
                     json={"password":NEW[1]}).status_code == 200
        assert c.get("/api/status", auth=FIRST).status_code == 401
        assert c.get("/api/status", auth=NEW).status_code == 200
        assert "Calendar control" in c.get("/", auth=NEW).text
    app2 = create_app(db, *FIRST, schedule=False, bootstrap=True)
    with TestClient(app2) as c:
        assert c.get("/api/status", auth=FIRST).status_code == 401
        assert c.get("/api/status", auth=NEW).status_code == 200
    assert NEW[1].encode() not in db.read_bytes()
    assert Store(db).admin_auth() is not None


def test_local_password_setup_allows_lan_login(tmp_path):
    db = tmp_path / "hub.db"
    save_password(Store(db), NEW[1])
    app = create_app(db, *FIRST, schedule=False, bootstrap=True)
    with TestClient(app, base_url="http://192.0.2.1:8080", client=("192.0.2.2", 1234)) as remote:
        assert remote.get("/", auth=FIRST).status_code == 401
        assert remote.get("/", auth=NEW).status_code == 200
        assert remote.get("/api/status", auth=NEW).status_code == 200
    assert NEW[1].encode() not in db.read_bytes()


def test_lan_setup_one_time_code(tmp_path):
    db = tmp_path / "hub.db"
    app = create_app(db, *FIRST, schedule=False, bootstrap=True, lan_setup=True)
    path = tmp_path / "setup-code"
    code = path.read_text().strip()
    assert len(code) == 20 and path.stat().st_mode & 0o777 == 0o600
    # The code survives an application restart until consumed.
    app = create_app(db, *FIRST, schedule=False, bootstrap=True, lan_setup=True)
    assert path.read_text().strip() == code
    payload = {"code":code,"password":NEW[1]}
    with TestClient(app, base_url="http://192.168.1.239:8080", client=("192.168.1.42", 1234)) as c:
        page = c.get("/")
        assert page.status_code == 200 and "Set up ICS Hub" in page.text
        assert code not in page.text and BOOTSTRAP_PASSWORD not in page.text
        assert c.get("/api/status", auth=FIRST).status_code == 403
        assert c.put("/api/auth/password", auth=FIRST, headers=WRITE, json={"password":NEW[1]}).status_code == 403
        assert c.post("/api/auth/setup", json=payload).status_code == 403
        assert c.post("/api/auth/setup", headers={**WRITE,"X-Forwarded-For":"192.168.1.42"}, json=payload).status_code == 403
        assert c.post("/api/auth/setup", headers=WRITE, json={**payload,"code":"0"*20}).status_code == 400
        assert path.exists()
        assert c.post("/api/auth/setup", headers=WRITE, json=payload).status_code == 200
        assert not path.exists()
        assert c.post("/api/auth/setup", headers=WRITE, json=payload).status_code == 400
        assert c.get("/api/status", auth=FIRST).status_code == 401
        assert c.get("/api/status", auth=NEW).status_code == 200
    app = create_app(db, *FIRST, schedule=False, bootstrap=True, lan_setup=True)
    assert not path.exists()
    with TestClient(app) as c:
        assert c.get("/api/status", auth=NEW).status_code == 200


def test_lan_setup_blocks_public_clients_and_preserves_existing_password(tmp_path):
    db = tmp_path / "hub.db"
    app = create_app(db, *FIRST, schedule=False, bootstrap=True, lan_setup=True)
    code = (tmp_path / "setup-code").read_text().strip()
    with TestClient(app, base_url="http://198.51.100.1:8080", client=("198.51.100.42", 1234)) as c:
        assert c.get("/").status_code == 403
        assert c.post("/api/auth/setup", headers=WRITE, json={"code":code,"password":NEW[1]}).status_code == 403
    save_password(Store(db), NEW[1])
    assert not (tmp_path / "setup-code").exists()
    app = create_app(db, *FIRST, schedule=False, bootstrap=True, lan_setup=True)
    with TestClient(app, base_url="http://192.168.1.239:8080", client=("192.168.1.42", 1234)) as c:
        assert c.get("/", auth=NEW).status_code == 200
        assert c.get("/", auth=FIRST).status_code == 401
    assert not (tmp_path / "setup-code").exists()


def test_existing_password_unchanged(tmp_path):
    app = create_app(tmp_path / "hub.db", *AUTH, schedule=False)
    with TestClient(app) as c:
        assert c.get("/api/status", auth=AUTH).status_code == 200
        assert "Calendar control" in c.get("/", auth=AUTH).text
        assert c.get("/api/status", auth=FIRST).status_code == 401


def release_fixture():
    version, revision, fingerprint = "1.3.1", "a" * 40, "b" * 64
    files = {path:(ROOT / path).read_bytes() for path in FILES if path.startswith("icshub/")}
    files["icshub/__init__.py"] = ('__version__ = "' + version + '"\n').encode()
    manifest = {"version":version, "revision":revision, "compatibility":fingerprint,
                "files":{path:sha256(data).hexdigest() for path,data in files.items()}}
    return manifest, files


def test_update_stage_backup_and_rollback(tmp_path):
    release, files = release_fixture()
    state = {"corrupt": False, "manifest": release}
    def provider(req):
        if str(req.url) == MANIFEST:
            return httpx.Response(200, json=state["manifest"])
        path = str(req.url).removeprefix(BASE_URL + release["revision"] + "/")
        content = files[path]
        if state["corrupt"] and path.endswith("app.py"):
            content = b"invalid"
        return httpx.Response(200, content=content)
    http = httpx.AsyncClient(transport=httpx.MockTransport(provider))
    store = Store(tmp_path / "hub.db")
    directory = tmp_path / "updates"
    updater = UpdateManager(store, directory=directory, fingerprint=release["compatibility"],
                            client=http, restart=Mock(), current="1.3.0")
    result = asyncio.run(updater.check())
    assert result["can_install"] and result["available"] == "1.3.1"
    with pytest.raises(ValueError):
        asyncio.run(updater.stage("1.3.1", "c" * 40))
    state["corrupt"] = True
    with pytest.raises(ValueError, match="integrity"):
        asyncio.run(updater.stage(release["version"], release["revision"]))
    assert not (directory / "releases/1.3.1").exists()
    state["corrupt"] = False
    result = asyncio.run(updater.stage(release["version"], release["revision"]))
    assert result["pending"] == "1.3.1"
    assert (directory / "backup-before-1.3.1.db").stat().st_mode & 0o777 == 0o600
    for name, data in files.items():
        assert (directory / "releases/1.3.1" / name).read_bytes() == data
    base = tmp_path / "baseline"
    (base / "icshub").mkdir(parents=True)
    (base / "icshub/__init__.py").write_text('__version__ = "1.3.0"\n')
    selected, trial = select_runtime(base, directory)
    assert selected == directory / "releases/1.3.1" and trial == "1.3.1"
    # A subsequent launcher invocation without startup confirmation rolls back.
    selected, trial = select_runtime(base, directory)
    assert selected == base and trial is None
    assert "restored" in read_state(directory)["result"]
    asyncio.run(http.aclose())


def test_update_manifest_rejects_traversal_and_system_mismatch(tmp_path):
    release, files = release_fixture()
    bad = {**release, "files":{**release["files"], "icshub/../../etc/passwd": "b" * 64}}
    with pytest.raises(ValueError):
        validate_manifest(json.dumps(bad))
    def provider(req):
        return httpx.Response(200, json=release)
    client = httpx.AsyncClient(transport=httpx.MockTransport(provider))
    updater = UpdateManager(Store(tmp_path/"hub.db"), directory=tmp_path/"update",
                            fingerprint="f"*64, current="1.3.0", client=client)
    result = asyncio.run(updater.check())
    assert result["update_available"] and not result["can_install"]
    with pytest.raises(ValueError, match="standalone"):
        asyncio.run(updater.stage(release["version"], release["revision"]))
    asyncio.run(client.aclose())


def test_update_api_requires_auth_and_confirmation(tmp_path):
    release, files = release_fixture()
    def provider(req):
        if str(req.url) == MANIFEST:
            return httpx.Response(200, json=release)
        return httpx.Response(200, content=files[str(req.url).removeprefix(BASE_URL + release["revision"] + "/")])
    store = Store(tmp_path/"hub.db")
    client = httpx.AsyncClient(transport=httpx.MockTransport(provider))
    restart = Mock()
    updater = UpdateManager(store, directory=tmp_path/"updates", fingerprint=release["compatibility"],
                            client=client, restart=restart, current="1.3.0")
    app = create_app(tmp_path/"hub.db", *AUTH, schedule=False, update_manager=updater)
    with TestClient(app) as c:
        assert c.get("/api/update").status_code == 401
        assert c.post("/api/update/check", auth=AUTH).status_code == 403
        assert c.post("/api/update/check", auth=AUTH, headers=WRITE).json()["can_install"]
        assert c.post("/api/update/install", auth=AUTH, headers=WRITE,
                      json={"version":release["version"],"revision":release["revision"]}).status_code == 400
    with TestClient(app, base_url="https://testserver") as c:
        r = c.post("/api/update/install", auth=AUTH, headers=WRITE,
                   json={"version":release["version"],"revision":release["revision"]})
        assert r.status_code == 200 and r.json()["pending"] == "1.3.1"
    restart.assert_called_once()
    asyncio.run(client.aclose())
