"""Authenticated admin UI and token-only read-only calendar publication."""
import asyncio
from contextlib import asynccontextmanager, suppress
from hashlib import sha256
import ipaddress
import os
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import __version__
from .auth import AdminAuth
from .calendar import merge, preview
from .publish import Publisher, SFTPConfigInput, sftp_connection
from .store import Store
from .sync import Syncer, normalize_url
from .update import UpdateManager

STATIC = Path(__file__).parent / "static"


class SourceInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    url: str = Field(min_length=1, max_length=4096)
    prefix: str = Field(default="", max_length=60)
    interval: int = Field(default=5, ge=1, le=1440)
    enabled: bool = True
    # Omitted on older clients' updates means retain the stored preference.
    all_day: bool | None = None

    @field_validator("url")
    @classmethod
    def validate_url(cls, value):
        return normalize_url(value)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value):
        if not value.strip():
            raise ValueError("Name must not be blank")
        return value.strip()


class PasswordInput(BaseModel):
    password: str = Field(min_length=12, max_length=256, repr=False)


class SetupInput(BaseModel):
    code: str = Field(min_length=1, max_length=64, repr=False)
    password: str = Field(min_length=12, max_length=256, repr=False)


class UpdateInput(BaseModel):
    version: str = Field(max_length=32)
    revision: str = Field(min_length=40, max_length=40)


class OutputInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    source_ids: list[int] = Field(default_factory=list, max_length=500)
    external_enabled: bool | None = None


def create_app(db_path=None, username=None, password=None, schedule=True, client=None,
               publisher_connection=sftp_connection, bootstrap=None, update_manager=None, lan_setup=None):
    username = username if username is not None else os.environ.get("ICS_HUB_USER", "admin")
    password = password if password is not None else os.environ.get("ICS_HUB_PASSWORD", "")
    store = Store(db_path or os.environ.get("ICS_HUB_DB", "data/hub.db"))
    if bootstrap is None:
        bootstrap = os.environ.get("ICS_HUB_BOOTSTRAP") == "1"
    if lan_setup is None:
        lan_setup = os.environ.get("ICS_HUB_LAN_SETUP") == "1"
    auth = AdminAuth(store, username, password, bootstrap, lan_setup)
    syncer = Syncer(store, client)
    publisher = Publisher(store, publisher_connection)
    basic = HTTPBasic(auto_error=False)
    updater = update_manager or UpdateManager(store)

    @asynccontextmanager
    async def lifespan(app):
        tasks = [asyncio.create_task(syncer.scheduler()), asyncio.create_task(publisher.scheduler())] if schedule else []
        try:
            updater.confirm_boot()
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(title="ICS Hub", version=__version__, docs_url=None,
                  redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.store = store
    app.state.syncer = syncer
    app.state.publisher = publisher
    app.state.updater = updater

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # FastAPI/Pydantic validation errors can echo input (including passwords).
        result = [{"loc": error["loc"], "msg": error["msg"], "type": error["type"]}
                  for error in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": result})

    def local_bootstrap(request):
        try:
            loopback = ipaddress.ip_address(request.client.host).is_loopback
        except (ValueError, AttributeError):
            loopback = False
        # First use must be direct localhost or an SSH port-forward, never a
        # reverse-proxied public request with a known default credential.
        return (loopback and request.url.hostname in ("localhost", "127.0.0.1", "::1")
                and not any(k == "forwarded" or k.startswith("x-forwarded-")
                            for k in request.headers))

    private_networks = tuple(ipaddress.ip_network(net) for net in (
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7", "fe80::/10"))

    def trusted_setup_peer(request):
        if any(k == "forwarded" or k.startswith("x-forwarded-") for k in request.headers):
            return False
        try:
            address = ipaddress.ip_address(request.client.host)
            if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
                address = address.ipv4_mapped
            return address.is_loopback or any(address.version == n.version and address in n for n in private_networks)
        except (ValueError, AttributeError):
            return False

    def verify(request: Request, credentials: HTTPBasicCredentials | None = Depends(basic)):
        if auth.code_pending():
            raise HTTPException(403, "Complete first-time setup with the one-time setup code.")
        if auth.pending() and not local_bootstrap(request):
            raise HTTPException(403, "First login must use localhost or a private SSH tunnel.")
        if credentials is None or not auth.verify(credentials.username, credentials.password):
            raise HTTPException(401, "Authentication required",
                                headers={"WWW-Authenticate": 'Basic realm="ICS Hub"'})
        return credentials

    def authenticate(request: Request, credentials: HTTPBasicCredentials | None = Depends(basic)):
        if auth.pending():
            raise HTTPException(403, "Complete first-time administrator setup first.")
        return verify(request, credentials)

    def mutation(_=Depends(authenticate), marker: str | None = Header(None, alias="X-ICS-Hub")):
        if marker != "1":
            raise HTTPException(403, "Missing request marker")

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        if not request.url.path.startswith("/calendar/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    def home(request: Request, credentials: HTTPBasicCredentials | None = Depends(basic)):
        if auth.code_pending():
            if trusted_setup_peer(request):
                return FileResponse(STATIC / "setup-code.html")
            return FileResponse(STATIC / "setup-required.html", status_code=403)
        if auth.pending() and not local_bootstrap(request):
            return FileResponse(STATIC / "setup-required.html", status_code=403)
        verify(request, credentials)
        return FileResponse(STATIC / ("setup.html" if auth.pending() else "index.html"))

    @app.post("/api/auth/setup")
    def complete_setup(values: SetupInput, request: Request,
                       marker: str | None = Header(None, alias="X-ICS-Hub")):
        if marker != "1" or not trusted_setup_peer(request):
            raise HTTPException(403, "Setup requires a direct trusted LAN connection.")
        try:
            auth.complete_setup(values.code, values.password)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True}

    @app.put("/api/auth/password")
    def change_password(values: PasswordInput, request: Request,
                        credentials=Depends(verify),
                        marker: str | None = Header(None, alias="X-ICS-Hub")):
        if marker != "1":
            raise HTTPException(403, "Missing request marker")
        if not local_bootstrap(request) and request.url.scheme != "https":
            raise HTTPException(400, "Change the password over HTTPS or a private SSH tunnel.")
        try:
            auth.change(credentials.username, credentials.password, values.password)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True}

    @app.get("/api/status", dependencies=[Depends(authenticate)])
    def status():
        outputs = store.outputs()
        return {"version": __version__, "sources": store.sources(),
                "outputs": publisher.output_status(outputs), "logs": store.logs(),
                "syncing": syncer.lock.locked(), "sftp": publisher.status(outputs),
                "update": updater.status()}

    @app.get("/api/update", dependencies=[Depends(authenticate)])
    def update_status():
        return updater.status()

    @app.post("/api/update/check", dependencies=[Depends(mutation)])
    async def check_update():
        return await updater.check()

    @app.post("/api/update/install", dependencies=[Depends(mutation)])
    async def install_update(values: UpdateInput, request: Request, background: BackgroundTasks):
        if not local_bootstrap(request) and request.url.scheme != "https":
            raise HTTPException(400, "Install updates over HTTPS or a private SSH tunnel.")
        try:
            result = await updater.stage(values.version, values.revision)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        async def restart_after_response():
            await asyncio.sleep(1)
            updater.restart()

        background.add_task(restart_after_response)
        return result

    @app.get("/api/sftp", dependencies=[Depends(authenticate)])
    def sftp_status():
        return publisher.status()

    @app.put("/api/sftp", dependencies=[Depends(mutation)])
    async def sftp_settings(values: SFTPConfigInput, request: Request):
        # The admin panel is LAN-first, but a hosting password must not cross plain
        # HTTP. Allow HTTPS or a local browser/SSH port-forward connection.
        if values.password and request.url.scheme != "https":
            try:
                loopback = ipaddress.ip_address(request.client.host).is_loopback
            except (ValueError, AttributeError):
                loopback = False
            if not loopback:
                raise HTTPException(400, "Enter hosting credentials over HTTPS or an SSH tunnel to localhost.")
        async with publisher.lock:
            try:
                store.save_sftp_config(values)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            publisher.next_run = 0
        return publisher.status()

    @app.post("/api/sftp/test", dependencies=[Depends(mutation)])
    async def test_sftp():
        return await publisher.test()

    @app.post("/api/sftp/publish", dependencies=[Depends(mutation)])
    async def publish_sftp():
        return await publisher.run(force=True)

    @app.post("/api/sources", dependencies=[Depends(mutation)], status_code=201)
    def create_source(values: SourceInput):
        return {"id": store.save_source(values)}

    @app.put("/api/sources/{sid}", dependencies=[Depends(mutation)])
    def update_source(sid: int, values: SourceInput):
        if store.save_source(values, sid) is None:
            raise HTTPException(404, "Source not found")
        publisher.next_run = 0
        return {"ok": True}

    @app.delete("/api/sources/{sid}", dependencies=[Depends(mutation)])
    def delete_source(sid: int):
        if not store.delete_source(sid):
            raise HTTPException(404, "Source not found")
        publisher.next_run = 0
        return {"ok": True}

    @app.post("/api/sync", dependencies=[Depends(mutation)])
    async def sync_all():
        await syncer.run(force=True)
        publisher.next_run = 0
        return {"ok": True}

    @app.post("/api/sources/{sid}/sync", dependencies=[Depends(mutation)])
    async def sync_source(sid: int):
        if not store.source(sid):
            raise HTTPException(404, "Source not found")
        await syncer.run(sid=sid, force=True)
        publisher.next_run = 0
        return {"ok": True}

    @app.post("/api/outputs", dependencies=[Depends(mutation)], status_code=201)
    async def create_output(values: OutputInput):
        async with publisher.lock:
            try:
                result = store.save_output(values)
            except ValueError as exc:
                raise HTTPException(400, str(exc))
            publisher.next_run = 0
        return {"id": result}

    @app.put("/api/outputs/{oid}", dependencies=[Depends(mutation)])
    async def update_output(oid: int, values: OutputInput):
        async with publisher.lock:
            try:
                if store.save_output(values, oid) is None:
                    raise HTTPException(404, "Output not found")
            except ValueError as exc:
                raise HTTPException(400, str(exc))
            publisher.next_run = 0
        return {"ok": True}

    @app.delete("/api/outputs/{oid}", dependencies=[Depends(mutation)])
    async def delete_output(oid: int):
        async with publisher.lock:
            if not store.delete_output(oid):
                raise HTTPException(400, "The default output cannot be deleted, or output not found")
            publisher.next_run = 0
        return {"ok": True}

    @app.post("/api/outputs/{oid}/rotate", dependencies=[Depends(mutation)])
    async def rotate(oid: int):
        async with publisher.lock:
            if not store.rotate_token(oid):
                raise HTTPException(404, "Output not found")
            publisher.next_run = 0
        return {"ok": True}

    @app.get("/api/outputs/{oid}/preview", dependencies=[Depends(authenticate)])
    def output_preview(oid: int):
        data = store.output_data(oid=oid)
        if not data:
            raise HTTPException(404, "Output not found")
        output, sources = data
        warnings = []
        cal = merge(sources, output["name"], warnings=warnings)
        return {"events": preview(cal), "count": len(cal.walk("VEVENT")),
                "warnings": warnings}

    @app.get("/calendar/{token}.ics")
    @app.head("/calendar/{token}.ics")
    def calendar(token: str, request: Request):
        data = store.output_data(token=token)
        if not data:
            raise HTTPException(404, "Calendar not found")
        output, sources = data
        payload = merge(sources, output["name"]).to_ical()
        etag = '"' + sha256(payload).hexdigest() + '"'
        headers = {"ETag": etag, "Cache-Control": "private, no-cache",
                   "Content-Disposition": 'inline; filename="merged.ics"'}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        return Response(payload, media_type="text/calendar; charset=utf-8", headers=headers)

    @app.get("/healthz")
    def health():
        return {"status": "ok", "version": __version__}

    return app
