"""Per-source all-day conversion, preserving date and recurrence semantics."""
import asyncio
from datetime import date, datetime, timedelta, timezone
import sqlite3
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient
from icalendar import Calendar, Timezone

from icshub.app import create_app
from icshub.calendar import merge, parse_calendar
from icshub.store import Store
from test_hub import AUTH, WRITE, event, feed
from test_publishing import Remote, SETTINGS


def timed(uid, start, end=None, **kw):
    e = event(uid, **kw)
    del e["DTSTART"]
    e.add("DTSTART", start)
    if end is not None:
        e.add("DTEND", end)
    return e


def converted(*events, zone=None, warnings=None):
    raw = feed(*events, timezone_component=zone)
    return parse_calendar(merge([(1, "", raw, True)], "All-day", warnings=warnings).to_ical())


@pytest.mark.parametrize("start,end,expected_end", [
    (datetime(2027, 1, 21, 8), datetime(2027, 1, 21, 17), date(2027, 1, 22)),
    (datetime(2027, 1, 21, 8), datetime(2027, 1, 23, 18), date(2027, 1, 24)),
    (datetime(2027, 1, 21, 8), datetime(2027, 1, 22, 0), date(2027, 1, 22)),
    (datetime(2027, 1, 21, 23), datetime(2027, 1, 22, 1), date(2027, 1, 23)),
    (datetime(2027, 1, 21, 8), None, date(2027, 1, 22)),
    (datetime(2027, 1, 21, 8), datetime(2027, 1, 21, 8), date(2027, 1, 22)),
])
def test_occupied_dates(start, end, expected_end):
    original = timed("date", start, end)
    result = converted(original).walk("VEVENT")[0]
    assert result.decoded("DTSTART") == start.date()
    assert result.decoded("DTEND") == expected_end
    assert result["DTSTART"].params["VALUE"] == "DATE"
    assert result["DTEND"].params["VALUE"] == "DATE"
    assert original.decoded("DTSTART") == start  # not edited
    assert str(result["UID"]) == "date"


def test_existing_all_day_duration_and_source_tz():
    day = timed("day", date(2027, 1, 21), date(2027, 1, 24))
    zone = ZoneInfo("Europe/Stockholm")
    start = datetime(2027, 3, 27, 23, 30, tzinfo=zone)
    duration = timed("duration", start, duration=timedelta(days=2))
    # UTC end is 00:00 on the 22nd in the DTSTART's local zone.
    tz = timed("tz", datetime(2027, 1, 21, 23, 0, tzinfo=zone),
               datetime(2027, 1, 21, 23, 0, tzinfo=timezone.utc))
    cal = converted(day, duration, tz, zone=Timezone.from_tzinfo(zone))
    events = {str(e["UID"]): e for e in cal.walk("VEVENT")}
    assert events["day"].decoded("DTSTART") == date(2027, 1, 21)
    assert events["day"].decoded("DTEND") == date(2027, 1, 24)
    assert events["duration"].decoded("DTSTART") == date(2027, 3, 27)
    assert events["duration"].decoded("DTEND") == date(2027, 3, 30)
    assert "DURATION" not in events["duration"]
    assert events["tz"].decoded("DTSTART") == date(2027, 1, 21)
    assert events["tz"].decoded("DTEND") == date(2027, 1, 22)
    assert "TZID" not in events["tz"]["DTSTART"].params


def test_recurrence_dates_moved_exception_and_cancellation():
    zone = ZoneInfo("Europe/Stockholm")
    start = datetime(2027, 1, 4, 9, tzinfo=zone)
    # Monday weekly rule; UNTIL is UTC and occurs before the time on Jan 25.
    master = timed("series", start, start + timedelta(hours=2),
                   rrule={"freq":"weekly", "byday":"MO", "until":datetime(2027, 1, 25, 7, tzinfo=timezone.utc)},
                   exdate=[start + timedelta(days=7)],
                   rdate=[start + timedelta(days=28)])
    moved = timed("series", start + timedelta(days=15, hours=3), sequence=2,
                  recurrence_id=start + timedelta(days=14))
    cancel = event("series", sequence=3, status="CANCELLED",
                   recurrence_id=start + timedelta(days=21))
    del cancel["DTSTART"]
    warnings = []
    result = converted(master, moved, cancel, zone=Timezone.from_tzinfo(zone), warnings=warnings)
    assert warnings == []
    a, b = result.walk("VEVENT")
    assert a.decoded("DTSTART") == date(2027, 1, 4)
    assert a["RRULE"]["FREQ"] == ["WEEKLY"] and a["RRULE"]["BYDAY"] == ["MO"]
    assert a["RRULE"]["UNTIL"] == [date(2027, 1, 24)]
    assert {x.dt for x in a["EXDATE"].dts} == {date(2027, 1, 11), date(2027, 1, 25)}
    assert a["RDATE"].dts[0].dt == date(2027, 2, 1)
    assert b.decoded("RECURRENCE-ID") == date(2027, 1, 18)
    assert b.decoded("DTSTART") == date(2027, 1, 19)
    assert b.decoded("DTEND") == date(2027, 1, 20)


def test_complex_recurrence_is_preserved_with_warning():
    original = event("hourly", rrule={"freq":"hourly", "count":6})
    warnings = []
    e = converted(original, warnings=warnings).walk("VEVENT")[0]
    assert e.decoded("DTSTART") == original.decoded("DTSTART")
    assert e["RRULE"]["FREQ"] == ["HOURLY"]
    assert "1 complex recurrence" in warnings[0]


def test_winner_controls_mode_and_range_exception():
    start = datetime(2027, 1, 4, 9, tzinfo=timezone.utc)
    a = timed("series", start, sequence=0, rrule={"freq":"weekly"})
    b = timed("series", start, sequence=1, rrule={"freq":"weekly"})
    exc = timed("series", start+timedelta(days=7), recurrence_id=start+timedelta(days=7))
    exc["RECURRENCE-ID"].params["RANGE"] = "THISANDFUTURE"
    result = parse_calendar(merge([(1, "", feed(a, exc), False),
                                   (2, "", feed(b), True)], "Merged").to_ical())
    master, exception = result.walk("VEVENT")
    assert master.decoded("DTSTART") == date(2027, 1, 4)
    assert exception.decoded("RECURRENCE-ID") == date(2027, 1, 11)
    assert exception["RECURRENCE-ID"].params["RANGE"] == "THISANDFUTURE"


def test_old_source_schema_migrates_without_changing_data(tmp_path):
    p = tmp_path / "legacy.db"
    with sqlite3.connect(p) as db:
        db.execute("""CREATE TABLE sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            url TEXT NOT NULL, prefix TEXT NOT NULL DEFAULT '',
            interval INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
            revision INTEGER NOT NULL DEFAULT 0, snapshot BLOB,
            etag TEXT, modified TEXT, event_count INTEGER NOT NULL DEFAULT 0,
            last_attempt REAL, last_success REAL, error TEXT)""")
        db.execute("INSERT INTO sources(name,url,interval,snapshot) VALUES(?,?,?,?)",
                   ("Existing", "https://upstream.test/old", 5, feed(event("old"))))
    store = Store(p)
    assert store.source(1)["all_day"] == 0
    assert store.source(1)["name"] == "Existing"
    assert parse_calendar(store.source(1)["snapshot"]).walk("VEVENT")[0]["UID"] == "old"


def test_toggle_updates_cached_local_and_external_feeds(tmp_path):
    remote = Remote()
    calls = []
    def fetch(request):
        calls.append(request)
        return httpx.Response(200, content=feed(event("s1"), event("s2", rrule={"freq":"weekly"})))
    client = httpx.AsyncClient(transport=httpx.MockTransport(fetch))
    app = create_app(tmp_path / "hub.db", *AUTH, schedule=False, client=client,
                     publisher_connection=remote.connect)
    with TestClient(app, base_url="https://testserver") as c:
        def mut(path, method="POST", data=None):
            return c.request(method, "/api/"+path, auth=AUTH, headers=WRITE, json=data)
        def get(path):
            return c.get("/api/"+path, auth=AUTH).json()
        vals = {"name":"My calendar", "url":"https://upstream.test/feed"}
        sid = mut("sources", data=vals).json()["id"]
        assert mut("sync").status_code == 200 and len(calls) == 1
        assert get("status")["sources"][0]["all_day"] == 0
        assert mut("sftp", "PUT", SETTINGS).status_code == 200
        assert mut("sftp/test").json()["ok"]
        assert mut("sftp", "PUT", {**SETTINGS,"enabled":True,"hosting_ready":True}).status_code == 200
        oid = mut("outputs", data={"name":"Test","source_ids":[sid],"external_enabled":True}).json()["id"]
        assert mut("sftp/publish").json()["ok"]
        out = next(o for o in get("status")["outputs"] if o["id"] == oid)
        url = "/calendar/" + out["token"] + ".ics"
        file = "/web/calendar/" + out["external_url"].rsplit("/", 1)[-1]
        snapshot = app.state.store.source(sid)["snapshot"]
        assert isinstance(parse_calendar(c.get(url).content).walk("VEVENT")[0].decoded("DTSTART"), datetime)
        assert mut(f"sources/{sid}", "PUT", {**vals,"all_day":True}).status_code == 200
        assert get("status")["sources"][0]["all_day"] == 1
        assert get(f"outputs/{oid}/preview")["events"][0]["all_day"]
        data = c.get(url).content
        assert all(type(e.decoded("DTSTART")) is date for e in parse_calendar(data).walk("VEVENT"))
        # Publisher detects changes without a new source fetch or URL update.
        assert app.state.publisher._publish()["ok"]
        assert remote.files[file] == data
        out2 = next(o for o in get("status")["outputs"] if o["id"] == oid)
        assert out["external_url"] == out2["external_url"] and out["token"] == out2["token"]
        assert len(calls) == 1 and app.state.store.source(sid)["snapshot"] == snapshot
        assert mut(f"sources/{sid}", "PUT", vals).status_code == 200  # legacy update
        assert get("status")["sources"][0]["all_day"] == 1
        assert mut(f"sources/{sid}", "PUT", {**vals,"all_day":False}).status_code == 200
        assert isinstance(parse_calendar(c.get(url).content).walk("VEVENT")[0].decoded("DTSTART"), datetime)
        assert app.state.publisher._publish()["ok"]
        assert isinstance(parse_calendar(remote.files[file]).walk("VEVENT")[0].decoded("DTSTART"), datetime)
        assert len(calls) == 1
    asyncio.run(client.aclose())


def test_selected_source_is_independent_and_existing_dates_unchanged():
    timed_on = event("one")
    timed_off = event("two")
    existing = timed("three", date(2027, 1, 21), date(2027, 1, 22))
    cal = parse_calendar(merge([(1, "", feed(timed_on, existing), True),
                                (2, "", feed(timed_off), False)], "Mixed").to_ical())
    events = {str(e["UID"]): e for e in cal.walk("VEVENT")}
    assert type(events["one"].decoded("DTSTART")) is date
    assert type(events["two"].decoded("DTSTART")) is datetime
    assert events["three"].to_ical() == existing.to_ical()


def test_single_time_selector_and_date_count():
    start = datetime(2027, 1, 4, 9, tzinfo=timezone.utc)
    e = timed("series", start, rrule={"freq":"weekly", "count":4, "byhour":9, "byminute":0})
    result = converted(e).walk("VEVENT")[0]
    assert result.decoded("DTSTART") == date(2027, 1, 4)
    assert result["RRULE"]["COUNT"] == [4]
    assert "BYHOUR" not in result["RRULE"] and "BYMINUTE" not in result["RRULE"]
