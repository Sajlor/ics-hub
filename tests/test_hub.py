import asyncio
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from icalendar import Calendar, Event, Timezone

from icshub.app import create_app
from icshub.calendar import merge, parse_calendar
from icshub.store import Store

AUTH = ("admin", "test-password-12345")
WRITE = {"X-ICS-Hub": "1"}


def feed(*events, timezone_component=None):
    cal = Calendar()
    cal.add("VERSION", "2.0")
    cal.add("PRODID", "-//Test//EN")
    if timezone_component:
        cal.add_component(timezone_component)
    for e in events:
        cal.add_component(e)
    return cal.to_ical()


def event(uid, summary="Event", sequence=0, **kwargs):
    e = Event()
    e.add("UID", uid)
    e.add("DTSTAMP", datetime(2026, 12, 1, tzinfo=timezone.utc))
    e.add("DTSTART", datetime(2027, 1, 2, 12, tzinfo=timezone.utc))
    e.add("SUMMARY", summary)
    e.add("SEQUENCE", sequence)
    for key, value in kwargs.items():
        e.add(key.replace("_", "-").upper(), value)
    return e


def test_recurrence_dedup_and_prefix():
    master = event("one", "Old", rrule={"freq": "weekly", "count": 4})
    new = event("one", "New", sequence=2, rrule={"freq": "weekly", "count": 4})
    rid = datetime(2027, 1, 9, 12, tzinfo=timezone.utc)
    exception = event("one", "Moved", recurrence_id=rid)
    cancel_rid = datetime(2027, 1, 16, 12, tzinfo=timezone.utc)
    cancellation = event("one", "Cancelled", sequence=3, recurrence_id=cancel_rid, status="CANCELLED")
    result = merge([(1, "", feed(master)), (2, "[WRC]", feed(new, exception, cancellation))], "Merged")
    events = result.walk("VEVENT")
    assert len(events) == 2
    assert str(events[0]["SUMMARY"]) == "[WRC] New"
    assert events[0]["RRULE"]["FREQ"] == ["WEEKLY"]
    assert events[0]["EXDATE"].dts[0].dt == cancel_rid
    assert events[1]["RECURRENCE-ID"].dt == rid
    assert str(events[1]["UID"]) == "one"


def test_cancel_master():
    original = event("one", "Original", rrule={"freq":"weekly"})
    cancellation = event("one", "Cancelled", sequence=2, status="CANCELLED")
    del cancellation["DTSTART"]
    result = merge([(1, "", feed(original)), (2, "", feed(cancellation))], "Merged")
    assert not result.walk("VEVENT")


@pytest.mark.parametrize("data", [
    b"not a calendar",
    b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n",
    b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n",
    b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:1\r\nDTSTART:garbage\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n",
])
def test_bad_feeds(data):
    with pytest.raises(ValueError):
        parse_calendar(data)


def test_all_day_and_timezone():
    from datetime import date
    from zoneinfo import ZoneInfo
    e = event("all-day")
    del e["DTSTART"]
    e.add("DTSTART", date(2027, 1, 2))
    t = event("tz")
    del t["DTSTART"]
    t.add("DTSTART", datetime(2027, 1, 2, 13, tzinfo=ZoneInfo("Europe/Stockholm")))
    zone = Timezone.from_tzinfo(ZoneInfo("Europe/Stockholm"))
    result = parse_calendar(merge([(1, "", feed(e,t,timezone_component=zone))], "Merged").to_ical())
    assert result.walk("VEVENT")[0].decoded("DTSTART") == date(2027, 1, 2)
    assert result.walk("VEVENT")[1]["DTSTART"].params["TZID"] == "Europe/Stockholm"
    assert result.walk("VTIMEZONE")


def test_sync_and_api(tmp_path):
    current = {
        "/a": (200, feed(event("a", "One"), event("b", "Two")), {"etag": '"v1"'}),
        "/b": (200, feed(event("c", "Three")), {}),
    }
    received = []

    def provider(request):
        received.append(request)
        code, content, headers = current[request.url.path]
        return httpx.Response(code, content=content, headers=headers)

    async_client = httpx.AsyncClient(transport=httpx.MockTransport(provider))
    app = create_app(tmp_path / "test.db", *AUTH, schedule=False, client=async_client)
    with TestClient(app) as c:
        assert c.get("/").status_code == 401
        assert c.get("/api/status").status_code == 401
        assert c.get("/", auth=AUTH).status_code == 200
        assert c.get("/static/app.js").status_code == 200
        assert c.post("/api/sync", auth=AUTH).status_code == 403
        assert c.post("/api/sources", auth=AUTH, headers=WRITE,
                      json={"name":"Invalid", "url":"file:///etc/passwd"}).status_code == 422
        a = c.post("/api/sources", auth=AUTH, headers=WRITE,
                   json={"name":"A", "url":"https://provider.test/a", "prefix":"[A]"}).json()["id"]
        b = c.post("/api/sources", auth=AUTH, headers=WRITE,
                   json={"name":"B", "url":"https://provider.test/b"}).json()["id"]
        assert c.post("/api/sync", auth=AUTH, headers=WRITE).status_code == 200
        s = c.get("/api/status", auth=AUTH).json()
        output = s["outputs"][0]
        url = "/calendar/" + output["token"] + ".ics"
        response = c.get(url)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/calendar")
        assert len(parse_calendar(response.content).walk("VEVENT")) == 3
        assert c.get(url, headers={"If-None-Match":response.headers["etag"]}).status_code == 304
        # HTTP 304 leaves cached data untouched, with conditional request.
        current["/a"] = (304, b"", {})
        c.post(f"/api/sources/{a}/sync", auth=AUTH, headers=WRITE)
        assert received[-1].headers["if-none-match"] == '"v1"'
        assert len(parse_calendar(c.get(url).content).walk("VEVENT")) == 3
        # An update both changes an event and removes another.
        current["/a"] = (200, feed(event("a", "Updated", sequence=1)), {"etag": '"v2"'})
        c.post(f"/api/sources/{a}/sync", auth=AUTH, headers=WRITE)
        events = parse_calendar(c.get(url).content).walk("VEVENT")
        assert [str(x["UID"]) for x in events] == ["a","c"]
        assert str(events[0]["SUMMARY"]) == "[A] Updated"
        log = c.get("/api/status", auth=AUTH).json()["logs"][0]
        assert log["removed"] == 1 and log["updated"] == 1
        # Server error and malformed response preserve good snapshot.
        for invalid in [(503, b"", {}), (200, b"<html>Login</html>", {})]:
            current["/a"] = invalid
            c.post(f"/api/sources/{a}/sync", auth=AUTH, headers=WRITE)
            assert len(parse_calendar(c.get(url).content).walk("VEVENT")) == 2
            assert c.get("/api/status", auth=AUTH).json()["sources"][0]["error"]
        # A valid empty feed removes every event from that source.
        current["/a"] = (200, feed(), {})
        c.post(f"/api/sources/{a}/sync", auth=AUTH, headers=WRITE)
        assert [str(e["UID"]) for e in parse_calendar(c.get(url).content).walk("VEVENT")] == ["c"]
        # Custom output contains only selected source, then removes it when disabled.
        oid = c.post("/api/outputs", auth=AUTH, headers=WRITE,
          json={"name":"Only B", "source_ids":[b]}).json()["id"]
        out = next(o for o in c.get("/api/status", auth=AUTH).json()["outputs"] if o["id"] == oid)
        custom_url = "/calendar/" + out["token"] + ".ics"
        assert len(parse_calendar(c.get(custom_url).content).walk("VEVENT")) == 1
        assert c.get(f"/api/outputs/{oid}/preview", auth=AUTH).json()["count"] == 1
        assert c.put(f"/api/sources/{b}", auth=AUTH, headers=WRITE,
                     json={"name":"B","url":"https://provider.test/b","enabled":False}).status_code == 200
        assert len(parse_calendar(c.get(custom_url).content).walk("VEVENT")) == 0
        # Rotation invalidates old subscription.
        assert c.post(f"/api/outputs/{oid}/rotate", auth=AUTH, headers=WRITE).status_code == 200
        assert c.get(custom_url).status_code == 404
        assert c.delete(f"/api/sources/{a}", auth=AUTH, headers=WRITE).status_code == 200
    asyncio.run(async_client.aclose())
    reopened = Store(tmp_path / "test.db")
    assert reopened.sources()[0]["name"] == "B"
    assert len(reopened.outputs()) == 2


def test_stale_sync_result_is_ignored(tmp_path):
    from icshub.app import SourceInput
    store = Store(tmp_path / "test.db")
    sid = store.save_source(SourceInput(name="A",url="https://example.test/a"))
    stale = store.source(sid)
    store.save_source(SourceInput(name="A",url="https://example.test/b"), sid)
    assert not store.complete_sync(stale, "ok", "stale", snapshot=feed(event("a")))
    assert store.source(sid)["snapshot"] is None
