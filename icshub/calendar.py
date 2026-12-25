"""Strict input validation and deterministic RFC 5545 aggregation."""
from copy import deepcopy
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import re

from icalendar import Calendar, vText

MAX_BYTES = 10 * 1024 * 1024
MAX_EVENTS = 50_000


def event_key(event):
    rid = event.get("RECURRENCE-ID")
    if rid is None:
        recurrence = ""
    else:
        dt = rid.dt
        if isinstance(dt, datetime) and dt.tzinfo:
            dt = dt.astimezone(timezone.utc)
        recurrence = dt.isoformat()
    return str(event["UID"]), recurrence


def parse_calendar(data):
    """Reject partial feeds rather than replacing a good snapshot with them."""
    if not data or len(data) > MAX_BYTES:
        raise ValueError("Empty response or calendar exceeds size limit")
    try:
        # Validate nesting before handing off RFC 5545 details to icalendar.
        raw = data.decode("utf-8-sig")
        unfolded = re.sub(r"\r?\n[ \t]", "", raw)
        stack = []
        roots = 0
        for line in unfolded.splitlines():
            if not line.strip():
                continue
            if line.upper().startswith("BEGIN:"):
                name = line[6:].upper()
                if not stack:
                    roots += 1
                    if name != "VCALENDAR" or roots != 1:
                        raise ValueError("Expected exactly one VCALENDAR")
                stack.append(name)
            elif line.upper().startswith("END:"):
                if not stack or stack.pop() != line[4:].upper():
                    raise ValueError("Unbalanced calendar component")
            elif not stack:
                raise ValueError("Unexpected content outside VCALENDAR")
        if stack or roots != 1:
            raise ValueError("Incomplete calendar")
        cal = Calendar.from_ical(raw)
        if str(cal.get("VERSION", "")) != "2.0":
            raise ValueError("Only iCalendar 2.0 is supported")
        events = cal.walk("VEVENT")
        if len(events) > MAX_EVENTS:
            raise ValueError("Calendar exceeds event limit")
        for component in cal.walk():
            if getattr(component, "errors", []):
                raise ValueError("Calendar contains unparseable properties")
        for event in events:
            if not event.get("UID") or isinstance(event["UID"], list):
                raise ValueError("Event missing a single UID")
            if not event.get("DTSTART") and not cancelled(event):
                raise ValueError("Event missing DTSTART")
            for prop in ("DTSTART", "DTEND", "RECURRENCE-ID"):
                if prop in event and not hasattr(event[prop], "dt"):
                    raise ValueError("Invalid date property")
            event_key(event)
        # Normalize before caching; no raw HTML or broken fragments persist.
        return cal
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeError) as exc:
        raise ValueError("Invalid or incomplete iCalendar feed") from exc


def cancelled(event):
    return str(event.get("STATUS", "")).upper() == "CANCELLED"


def rank(event):
    try:
        seq = int(event.get("SEQUENCE", 0))
    except (TypeError, ValueError):
        seq = 0
    stamps = []
    for key in ("LAST-MODIFIED", "DTSTAMP"):
        dt = getattr(event.get(key), "dt", None)
        if isinstance(dt, datetime):
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            stamps.append(dt.timestamp())
    return seq, max(stamps, default=0), int(cancelled(event))


def best_events(cal):
    result = {}
    for event in cal.walk("VEVENT"):
        key = event_key(event)
        if key not in result or rank(event) > rank(result[key]):
            result[key] = event
    return result


def event_map(cal):
    return {key: event.to_ical() for key, event in best_events(cal).items()}


def diff(old, new):
    a = event_map(old) if old else {}
    b = event_map(new)
    return {
        "added": len(b.keys() - a.keys()),
        "updated": sum(a[k] != b[k] for k in a.keys() & b.keys()),
        "removed": len(a.keys() - b.keys()),
    }


def _rewrite_tz(component, mapping):
    for sub in component.walk():
        for _, prop in sub.property_items(recursive=False):
            params = getattr(prop, "params", {})
            if "TZID" in params and str(params["TZID"]) in mapping:
                params["TZID"] = mapping[str(params["TZID"])]


class AllDayUnsupported(ValueError):
    """The series cannot be converted losslessly to date-based recurrence."""


def _in_zone(value, zone):
    # Floating times retain their wall-clock values; dates are timezone-free.
    if isinstance(value, datetime) and value.tzinfo is not None and zone is not None:
        return value.astimezone(zone)
    return value


def _date(value, zone=None):
    value = _in_zone(value, zone)
    return value.date() if isinstance(value, datetime) else value


def _replace_date(event, key, value, zone=None):
    prop = event[key]
    params = {k: v for k, v in prop.params.items() if k not in ("TZID", "VALUE")}
    del event[key]
    event.add(key, _date(value, zone), parameters=params)


def _values(event, key):
    props = event.get(key, [])
    if not isinstance(props, list):
        props = [props]
    return [entry.dt for prop in props for entry in prop.dts]


def _date_list(event, key, zone):
    if key not in event:
        return
    values = _values(event, key)
    if any(not isinstance(value, date) for value in values):
        # RDATE PERIOD can encode a different duration for each occurrence.
        raise AllDayUnsupported("Period recurrence dates")
    days = sorted({_date(value, zone) for value in values})
    del event[key]
    if days:
        event.add(key, days, parameters={"VALUE": "DATE"})


def _date_rule(event, original_start, zone):
    rule = event.get("RRULE")
    if rule is None:
        return
    if isinstance(rule, list) or not isinstance(original_start, datetime):
        raise AllDayUnsupported("Multiple or incompatible recurrence rules")
    freq = rule.get("FREQ", [])
    if len(freq) != 1 or str(freq[0]).upper() not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY"):
        raise AllDayUnsupported("Sub-daily recurrence")
    # Removing a time selector is valid only when it selects exactly the
    # master's original time. Multiple times per date or a different time
    # can change COUNT, BYSETPOS and cancellation meaning.
    for key, expected in (("BYHOUR", original_start.hour),
                          ("BYMINUTE", original_start.minute),
                          ("BYSECOND", original_start.second)):
        if key in rule:
            if len(rule[key]) != 1 or int(rule[key][0]) != expected:
                raise AllDayUnsupported("Multiple or differing times per recurrence")
            del rule[key]
    if "UNTIL" in rule:
        until = rule["UNTIL"]
        if len(until) != 1:
            raise AllDayUnsupported("Multiple recurrence end dates")
        local_until = _in_zone(until[0], zone)
        until_day = _date(local_until)
        # UNTIL is inclusive. If its local time is earlier than the series'
        # occurrence time, the final calendar day must also be excluded.
        if isinstance(local_until, datetime) and local_until.time() < original_start.time():
            until_day -= timedelta(days=1)
        rule["UNTIL"] = [until_day]


def _all_day_event(event, series_zone):
    """Create date-only boundaries, retaining the occupied local calendar days."""
    start = getattr(event.get("DTSTART"), "dt", None)
    if isinstance(start, datetime):
        zone = start.tzinfo
        end = getattr(event.get("DTEND"), "dt", None)
        if end is None and "DURATION" in event:
            end = start + event.decoded("DURATION")
        start_day = start.date()
        end = _in_zone(end, zone)
        if isinstance(end, datetime):
            # DTEND is exclusive. A midnight end does not occupy that day.
            end_day = end.date() + (timedelta(days=1) if end.time() != time.min else timedelta())
        elif isinstance(end, date):
            end_day = end
        else:
            end_day = start_day + timedelta(days=1)
        end_day = max(end_day, start_day + timedelta(days=1))
        _date_rule(event, start, zone)
        _replace_date(event, "DTSTART", start_day)
        for key in ("DTEND", "DURATION"):
            if key in event:
                del event[key]
        event.add("DTEND", end_day)
    # The recurrence identifier is in the master's frame of reference, even
    # for moved exceptions whose DTSTART is in another timezone.
    recurrence = event.get("RECURRENCE-ID")
    if recurrence is not None and isinstance(recurrence.dt, datetime):
        _replace_date(event, "RECURRENCE-ID", recurrence.dt, series_zone)
    for key in ("RDATE", "EXDATE"):
        # Existing DATE lists need no rewriting.
        if key in event and any(isinstance(v, datetime) or not isinstance(v, date)
                                for v in _values(event, key)):
            _date_list(event, key, series_zone)


def _convert_series(events):
    # Convert the complete deduplicated series together so master, exception
    # identities and cancellation dates never have incompatible value types.
    master = next((e for e in events if "RECURRENCE-ID" not in e), events[0])
    start = getattr(master.get("DTSTART"), "dt", None)
    zone = start.tzinfo if isinstance(start, datetime) else None
    # Distinct recurrence instants on a single date can make date-only
    # exceptions ambiguous. Refuse conversion rather than deleting an event.
    seen = {}
    instants = _values(master, "RDATE") + _values(master, "EXDATE")
    if start is not None:
        instants.append(start)
    instants.extend(e["RECURRENCE-ID"].dt for e in events if "RECURRENCE-ID" in e)
    for value in instants:
        if not isinstance(value, date):
            raise AllDayUnsupported("Period recurrence dates")
        local = _in_zone(value, zone)
        day = _date(local)
        if day in seen and seen[day] != local:
            raise AllDayUnsupported("Ambiguous recurrence dates")
        seen[day] = local
    converted = deepcopy(events)
    for event in converted:
        _all_day_event(event, zone)
    return converted


def merge(sources, name, warnings=None):
    """Ordered sources: (source ID, prefix, snapshot bytes[, all_day flag]).

    VEVENT identity = UID + RECURRENCE-ID. Highest sequence / timestamp wins.
    Convert after deduplication so the original UID/instant determines the winner.
    """
    out = Calendar()
    out.add("prodid", "-//Sajlor//ICS Hub 1.0//EN")
    out.add("version", "2.0")
    out.add("calscale", "GREGORIAN")
    out.add("X-WR-CALNAME", name)
    zones = {}
    winners = {}
    for sid, prefix, data, *options in sources:
        all_day = bool(options and options[0])
        if not data:
            continue
        cal = parse_calendar(data)
        mapping = {}
        for zone in cal.walk("VTIMEZONE"):
            tzid = str(zone.get("TZID", ""))
            if not tzid:
                continue
            signature = sha256(zone.to_ical()).hexdigest()
            key = tzid
            if key in zones and zones[key][0] != signature:
                key = f"{tzid}-icshub-{signature[:16]}"
                mapping[tzid] = key
            if key not in zones:
                zone = deepcopy(zone)
                zone["TZID"] = vText(key)
                zones[key] = (signature, zone)
        for key, original in best_events(cal).items():
            candidate = (rank(original), -sid)
            if key in winners and candidate <= winners[key][0]:
                continue
            event = deepcopy(original)
            _rewrite_tz(event, mapping)
            if prefix and not cancelled(event):
                event["SUMMARY"] = vText(prefix + " " + str(event.get("SUMMARY", "")))
            winners[key] = (candidate, event, all_day)
    # A cancelled master suppresses its whole series. A cancelled occurrence
    # becomes EXDATE on its master so clients do not recreate the occurrence.
    cancelled_series = {
        uid for (uid, rid), (_, event, _) in winners.items() if not rid and cancelled(event)
    }
    for (uid, rid), (_, event, _) in winners.items():
        if not rid or not cancelled(event) or uid in cancelled_series:
            continue
        master = winners.get((uid, ""))
        recurrence = event["RECURRENCE-ID"]
        if master and str(recurrence.params.get("RANGE", "")).upper() != "THISANDFUTURE":
            params = {k: v for k, v in recurrence.params.items() if k != "RANGE"}
            master[1].add("EXDATE", recurrence.dt, parameters=params)
    for _, zone in zones.values():
        out.add_component(zone)
    series = {}
    for (uid, rid), (_, event, all_day) in sorted(winners.items()):
        if uid in cancelled_series:
            continue
        if cancelled(event):
            # RANGE cancellation cannot safely be reduced to one EXDATE.
            r = event.get("RECURRENCE-ID")
            if r is None or str(r.params.get("RANGE", "")).upper() != "THISANDFUTURE" or (uid, "") not in winners:
                continue
        series.setdefault(uid, []).append((event, all_day))
    skipped = 0
    for members in series.values():
        events = [event for event, _ in members]
        # The winning master controls the mode of its entire series. With no
        # master, use the first winning exception's setting consistently.
        mode = next((mode for event, mode in members if "RECURRENCE-ID" not in event),
                    members[0][1])
        if mode and any(isinstance(getattr(e.get("DTSTART"), "dt", None), datetime)
                        or isinstance(getattr(e.get("RECURRENCE-ID"), "dt", None), datetime)
                        for e in events):
            try:
                events = _convert_series(events)
            except (ValueError, TypeError, OverflowError, AttributeError, KeyError):
                # Rare complex recurrence cannot be mapped faithfully onto
                # dates. Keep the original series and disclose in admin preview.
                skipped += 1
        for event in events:
            out.add_component(event)
    if skipped and warnings is not None:
        warnings.append(f"{skipped} complex recurrence series kept original times to preserve schedule accuracy.")
    return out


def preview(cal, limit=100):
    rows = []
    for event in cal.walk("VEVENT"):
        if cancelled(event):
            continue
        start = getattr(event.get("DTSTART"), "dt", None)
        rows.append({
            "summary": str(event.get("SUMMARY", "(Untitled)")),
            "start": start.isoformat() if start else "",
            "all_day": isinstance(start, date) and not isinstance(start, datetime),
            "location": str(event.get("LOCATION", "")),
            "recurring": "RRULE" in event or "RECURRENCE-ID" in event,
        })
    return sorted(rows, key=lambda x: x["start"])[:limit]
