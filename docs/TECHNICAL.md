# ICS Hub v1.3.2 — Technical guide

## Architecture

```mermaid
flowchart TD
    A[Upstream ICS feeds] --> B[Fetch and validate]
    B --> C[(SQLite snapshots)]
    D[Webconfig and REST API] --> E[Source and output settings]
    E --> B
    E --> F[Merge selected events]
    C --> F
    F --> G[Local subscription endpoint]
    F --> H[Optional SFTP publisher]
    H --> I[Static HTTPS host]
    G --> J[Calendar client]
    I --> J
```

Local requests use current stored snapshots. External delivery adds a separate
publication interval and the client's own refresh interval. See the
[publishing guide](PUBLISHING.md) for deployment checks and revocation.

FastAPI and Uvicorn serve the admin interface, REST API and calendar feeds.
HTTPX fetches sources concurrently (up to 4), with a 45-second per-source fetch
deadline, five redirects and a 10 MiB decompressed payload limit. A scheduler
checks due sources every 10 seconds. Each source's interval is measured from
its last completed attempt. A single worker is required. SQLite writes the
new snapshot and log entry in one transaction. A source revision prevents an
in-flight fetch from reinstating data after that source is edited/deleted.

v1 uses full snapshots and serves assembled ICS on demand (no historical
append-only cache). Deduplication is by UID and normalized RECURRENCE-ID;
ties resolve by sequence, timestamp, cancellation then oldest source ID.
Original UID is retained, enabling subscribers to recognize changed
events. This assumes producers use globally unique event UIDs. Shared
calendar events that use different UIDs cannot reliably be deduplicated.

Custom timezone definitions are copied; conflicting definitions of the same
TZID are namespaced in the output. IANA timezones and floating times remain
as supplied. No recurrence expansion, cross-calendar semantic deduplication
or CalDAV writing is attempted. The parser is bounded and rejects broken
component nesting, missing UID/start for non-cancelled events and invalid
properties. It cannot detect every semantically incorrect but valid feed.

Optional external publishing independently checks merged snapshots on a
configurable interval, uses SHA-256 content digests to skip unchanged payloads,
and uploads via pinned-host-key SFTP with POSIX atomic replacement. A durable
SQLite file ledger is written before transmission and used to retry remote
revocations. External tokens are separate from local tokens. See
[external publishing](PUBLISHING.md) for staging, security and setup details.

## All-day conversion (v1.2.0)

Each source has an additive SQLite `all_day` boolean, default false. On
update, omitting the field preserves the previous setting for older API
clients; explicit true/false changes it. Store and synchronize unmodified
snapshots. Merge selects winners by original UID/recurrence identity and
then transforms the winning events; a series follows its winning master's
setting even when a winning exception is from another source. A source
setting change takes effect in local outputs without a refetch and schedules
an SFTP publication check. Tokens are untouched.

Timed DTSTART becomes a VALUE=DATE in its encoded timezone (floating
wall-clock or UTC as encoded). DTEND/DURATION become an exclusive DATE end,
including each occupied calendar date but excluding an exact-midnight end.
Missing or nonpositive duration becomes one day. Existing date-only events
are retained. For timezoned DTSTART, an aware DTEND is interpreted in the
start's timezone before conversion. Ordinary recurring series have DATE
RECURRENCE-ID, EXDATE, RDATE and UNTIL values; RANGE is retained where
applicable. A time selector matching the single original start time can
be removed without changing its date rule. Intraday recurrence, ambiguous
same-day recurrence instants and special RDATE periods cannot faithfully map
to one date per occurrence; such a series remains timed and Preview reports
a warning. Alarms are retained, so relative alarm times may change with
new date-only boundaries. Calendar-client refresh timing is unchanged.

## Administrator setup and software updates (v1.3.0)

The v1.3.2 installer enables one-time browser setup on direct trusted private
LAN and loopback addresses. The service generates an 80-bit random setup code
in the database directory (`setup-code`, mode 0600) on pending bootstrap, and
reuses it across restarts. The installer displays the code after the service
health check; the setup endpoint consumes the code atomically with a password
change and deletes the file. The database password hash is authoritative; a
used code cannot reset the password. Admin APIs are blocked while setup is
pending, including requests using the former default password. Forwarded or
public clients cannot complete LAN setup. Legacy installations without LAN
setup enabled retain the old localhost-only bootstrap behavior. Existing
credentials are retained. PBKDF2-HMAC-SHA256 with a random salt stores the new
password. The installer verifies imports as the service user and checks the
health endpoint before reporting success. HTTP setup is not encryption;
restrict it to trusted private networks and use HTTPS for remote administration.

The official public distribution at https://github.com/Sajlor/ics-hub
publishes a version manifest at releases/latest.json. The application checks
the manifest over HTTPS, accepts only newer stable versions from that fixed
repository, downloads bounded allowlisted package files from an exact commit
and verifies SHA-256 per file. A root-owned installation fingerprint of
requirements, installer, systemd unit and launcher must match. A compatible
update stages a new app under /var/lib/ics-hub/updates (service-user only),
backs up SQLite, and requests a systemd restart. The stable launcher chooses
the new runtime; startup confirmation selects it permanently, or if startup
fails before confirmation, the next start falls back. No root commands or pip
are run by the Webconfig. The hashes verify integrity against the trusted
channel, not an independent digital signature. App backup/rollback does not
automatically roll back the database. Manual installer required for system changes
and upgrades from pre-1.3.0. Docker remains manually rebuilt.

## API

All admin endpoints require HTTP Basic authentication.
All state-changing calls also require `X-ICS-Hub: 1`. There is no CORS.
The following examples use localhost, not remote cleartext HTTP.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | /api/auth/setup | Consume a one-time setup code and set administrator password (trusted direct LAN) |
| PUT | /api/auth/password | Force initial password change (local setup), or change via HTTPS/local tunnel |
| GET | /api/update | Current/latest version and update status |
| POST | /api/update/check | Search the fixed official release manifest |
| POST | /api/update/install | Stage the checked compatible version/revision and restart |
| GET | /api/status | Sources, outputs, latest logs, sync and SFTP state |
| GET | /api/sftp | Redacted SFTP configuration and status |
| PUT | /api/sftp | Save configuration; passwords accepted only via HTTPS or loopback |
| POST | /api/sftp/test | Test saved credentials and atomic file operations |
| POST | /api/sftp/publish | Force publication and remote cleanup |
| POST | /api/sources | Create a source |
| PUT | /api/sources/{id} | Replace a source configuration |
| DELETE | /api/sources/{id} | Delete and exclude a source |
| POST | /api/sync | Force sync of all enabled sources |
| POST | /api/sources/{id}/sync | Force one enabled source |
| POST | /api/outputs | Create a custom output |
| PUT | /api/outputs/{id} | Edit output |
| DELETE | /api/outputs/{id} | Delete custom output |
| POST | /api/outputs/{id}/rotate | Rotate local and external secret tokens |
| GET | /api/outputs/{id}/preview | First 100 sorted event components, all-day indicators and conversion warnings |
| GET/HEAD | /calendar/{token}.ics | Token-authorized ICS feed, ETag |
| GET | /healthz | Liveness/version (unauthenticated) |

```bash
# curl prompts for the admin password.
curl -u admin http://127.0.0.1:8080/api/status

curl -u admin -H 'X-ICS-Hub: 1' -H 'Content-Type: application/json' \
  -X POST http://127.0.0.1:8080/api/sources \
  -d '{"name":"Work","url":"https://example.invalid/calendar.ics","interval":5,"prefix":"[Work]","enabled":true,"all_day":true}'

curl -u admin -H 'X-ICS-Hub: 1' \
  -X POST http://127.0.0.1:8080/api/sync

curl -u admin -H 'X-ICS-Hub: 1' -H 'Content-Type: application/json' \
  -X POST http://127.0.0.1:8080/api/outputs \
  -d '{"name":"Work only","source_ids":[1]}'
```

The default output tracks all enabled sources; its name and external publication selection are editable.
Custom outputs retain their explicit selection. Disabling a source keeps its
cache but excludes it from all outputs; re-enabling makes cached data
available until the next successful fetch. Editing a URL explicitly clears
the previous snapshot and validators to avoid mixing unrelated calendars.
The log counts event component changes *before* merged deduplication;
a cancellation is normally an updated component.

## Limits and operational notes

- The service supports regular complete iCalendar 2.0 calendar feeds, not
  incremental change/delta APIs, event invitations or CalDAV servers.
- Up to 50,000 VEVENT components per source and 10 MiB payload per fetch.
- Tokenized links cannot be guessed feasibly, but are bearer credentials.
  Use TLS externally; avoid exposing port 8080 directly.
- A trusted admin can configure internal HTTP(S) destinations. This is
  intentional for LAN sources; do not make admin/API available to untrusted users.
- A legitimate empty calendar clears cached entries on successful fetch.
  Providers that return misleading valid empty snapshots cannot be distinguished
  automatically. There is no stale-age expiry; errors retain last good data.
- Browser preview lists components and does not expand RRULE.
- External calendar refresh time and handling of recurring cancellations
  depend on the receiving client.
- For a source with a large number of events, generating each requested
  merged representation consumes CPU; the Pi Zero 2 W performance should
  be tested with actual source sizes.
- No production passwords, tokens or real source URLs are committed. The documented initial password is usable only through local first-login setup; other initial passwords must be at least 12 characters.
