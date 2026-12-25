"""Fetch complete snapshots; network or parse failures never replace cache."""
import asyncio
import time
from urllib.parse import urlsplit

import httpx

from .calendar import MAX_BYTES, best_events, diff, parse_calendar


def normalize_url(value):
    value = value.strip()
    if value.lower().startswith("webcal://"):
        value = "https://" + value[9:]
    try:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password or parts.fragment:
            raise ValueError
        _ = parts.port
    except ValueError as exc:
        raise ValueError("Use an http(s) or webcal URL without credentials or fragment") from exc
    return value


async def download(client, source):
    headers = {"Accept": "text/calendar, application/ics, */*;q=0.1"}
    if source["etag"]:
        headers["If-None-Match"] = source["etag"]
    if source["modified"]:
        headers["If-Modified-Since"] = source["modified"]
    async with client.stream("GET", normalize_url(source["url"]), headers=headers) as response:
        if response.status_code == 304:
            if source["snapshot"] is None:
                raise ValueError("Unexpected not-modified response without cache")
            return None, None, None
        if response.status_code != 200:
            raise ValueError(f"HTTP {response.status_code}")
        data = bytearray()
        async for chunk in response.aiter_bytes(chunk_size=65536):
            data.extend(chunk)
            if len(data) > MAX_BYTES:
                raise ValueError("Feed exceeds 10 MiB limit")
        return bytes(data), response.headers.get("etag"), response.headers.get("last-modified")


class Syncer:
    def __init__(self, store, client=None):
        self.store = store
        self.client = client
        self.lock = asyncio.Lock()

    async def one(self, sid):
        source = self.store.source(sid)
        if not source or not source["enabled"]:
            return
        try:
            if self.client is not None:
                raw, etag, modified = await asyncio.wait_for(download(self.client, source), timeout=45)
            else:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(15, connect=8), follow_redirects=True,
                    max_redirects=5, trust_env=False,
                    headers={"User-Agent": "ICS-Hub/1.0"},
                ) as client:
                    raw, etag, modified = await asyncio.wait_for(download(client, source), timeout=45)
            if raw is None:
                self.store.complete_sync(source, "ok", "Not modified (HTTP 304)",
                                         last_success=time.time(), error=None)
                return
            cal = parse_calendar(raw)
            previous = parse_calendar(source["snapshot"]) if source["snapshot"] else None
            changes = diff(previous, cal)
            self.store.complete_sync(source, "ok", "Snapshot updated", changes,
                snapshot=cal.to_ical(), etag=etag, modified=modified,
                event_count=len(best_events(cal)), last_success=time.time(), error=None)
        except (httpx.HTTPError, asyncio.TimeoutError, ValueError) as exc:
            # URLs and provider tokens must not appear in logs.
            if isinstance(exc, (httpx.HTTPError, asyncio.TimeoutError)):
                message = "Feed request failed or timed out"
            else:
                message = str(exc)
            self.store.complete_sync(source, "error", message, error=message)

    async def run(self, sid=None, force=False):
        async with self.lock:
            now = time.time()
            sources = [s for s in self.store.sources() if s["enabled"] and
                (sid is None or s["id"] == sid) and
                (force or s["last_attempt"] is None or now - s["last_attempt"] >= s["interval"] * 60)]
            semaphore = asyncio.Semaphore(4)

            async def limited(source):
                async with semaphore:
                    await self.one(source["id"])

            await asyncio.gather(*(limited(source) for source in sources))

    async def scheduler(self):
        while True:
            try:
                await self.run()
            except Exception:
                # A database/programming error is not silently swallowed.
                import logging
                logging.exception("Scheduled sync failed")
            await asyncio.sleep(10)
