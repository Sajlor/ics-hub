# ICS Hub v1.3.2

A lightweight, self-hosted calendar aggregation service for Raspberry Pi and Linux.
Subscribe to multiple iCalendar (.ics) feeds and publish one or more live, merged
calendar URLs for Apple Calendar, Outlook, Google Calendar or other subscribers.

**SAJLOR Technologies · Calendar aggregation**

Webconfig uses the SAJLOR Technologies dark visual identity: black workspace,
graphite surfaces and cobalt-blue primary actions. The original transparent
[Technologies logo](icshub/static/sajlor-technologies.svg) is bundled locally
with no external logo or font requests. Software and documentation are MIT
licensed; brand artwork is excluded as described in [NOTICE](NOTICE).

## Install on Raspberry Pi

Recommended: Raspberry Pi OS Lite or Desktop (64-bit), Bookworm or later.
A Pi Zero 2 W, Pi 4 or Pi 5 should be sufficient for a small number of feeds.
Physical Pi performance has not yet been measured.

**Standalone installation:** Download [ICS-Hub-v1.3.2-install.sh](https://raw.githubusercontent.com/Sajlor/ics-hub/main/releases/ICS-Hub-v1.3.2-install.sh), copy it
to the Pi and run `sudo bash ICS-Hub-v1.3.2-install.sh`. A GitHub account or
checkout on the Pi is not required. Internet access is still required for
the OS and Python dependencies. See [standalone installer](docs/STANDALONE.md).

Alternatively, from the Pi terminal:

```bash
git clone https://github.com/Sajlor/ics-hub.git
cd ics-hub
sudo bash install.sh
```

After installation, open the Pi's Webconfig URL displayed in the terminal.
Enter the **one-time setup code**, then choose your administrator password (at
least 12 printable ASCII characters). No SSH tunnel or predefined web password
is needed. Sign in as **admin** with the new password. If necessary, display
the unused code again with `sudo cat /var/lib/ics-hub/setup-code` on the Pi.
The code is valid once, only on a direct private LAN or localhost connection.
Existing administrator passwords are retained. The HTTP LAN setup is not
encrypted; only use it on a trusted network and never forward port 8080 to the
internet. Use HTTPS or an SSH tunnel for remote administration.

The standalone script can be run in Terminal and requests sudo if needed.
Downloading a shell script through a browser may strip its executable bit;
`bash ICS-Hub-v1.3.2-install.sh` works regardless of the executable bit.
[ZIP package](https://raw.githubusercontent.com/Sajlor/ics-hub/main/releases/ICS-Hub-v1.3.2.zip) contains the same installer and instructions.

[Installation guide in English](docs/INSTALLATION.en.md) ·
[Installationsguide på svenska](docs/INSTALLATION.md) ·
[Technical / REST API guide](docs/TECHNICAL.md) ·
[External SFTP publishing guide](docs/PUBLISHING.md)

## Webconfig

1. **Add source**: enter the calendar subscription URL, optional event prefix,
   and refresh interval (1–1440 minutes). Optionally select **Convert events to
   all-day events** to ignore start/end times for that source.
2. **Sync all**: immediately fetch enabled calendars, or use individual **Sync**.
3. **Published calendars**: the default output includes all enabled sources;
   add other outputs containing specific sources.
4. **Copy URL**: subscribe to this secret URL in your calendar application's
   subscribe-from-URL feature. Do not import it as a static file.
5. **Preview**: inspect the stored event components. Recurrences are not expanded.
6. **Synchronization log**: inspect additions, changed/removed components and
   fetch errors. **Reset link** revokes an existing subscription URL.

7. **Configuration → Software updates**: search the official public release channel and install compatible updates via HTTPS or an SSH tunnel. The app restarts automatically. Dependency or system changes require the standalone installer.
8. **Configuration → SFTP publishing** (optional): configure a dedicated external
   HTTPS directory and SFTP connection. Test and enable it, then explicitly
   select which calendars to publish externally. See the [publishing guide](docs/PUBLISHING.md).
   No inbound Pi connection is necessary.

## Per-source all-day conversion

Edit a source under **Calendars → Calendar sources**, then enable
**Convert events to all-day events**. The setting is off by default, including
for existing sources on upgrade. It applies to every merged output containing
that source, including SFTP publications, and can be reversed at any time.

The conversion keeps the original event's local calendar dates (TZID or
floating wall-clock time; UTC dates for UTC events), with an exclusive end
date. Same-day events become one-day events; multi-day events retain every
occupied day. An event ending at midnight does not occupy that final day.
Existing date-only events stay unchanged. Standard day-based recurring series
retain their rules, exceptions and cancellations. Complex recurrence that
cannot be represented faithfully with dates (e.g. hourly series, multiple
times on one day, or RDATE periods) keeps its original timing; Preview displays
a warning. Original cached snapshots and subscription URLs are unchanged.

## Synchronization behaviour

| Upstream change | Published calendar |
| --- | --- |
| New event | Appears on next successful sync |
| Changed event | Replaced, preserving its original UID |
| Event disappears from a valid complete feed | Removed |
| Entire feed becomes a valid empty calendar | That source contributes no events |
| HTTP 304 (not modified) | Cached snapshot retained |
| Network error, non-200 response, malformed/incomplete ICS | Last known good snapshot retained; source marked error |
| Source disabled/deleted | Immediately excluded from outputs |
| Source URL changed | Old snapshot is cleared; next successful fetch populates the new source |
| Duplicate UID/recurrence ID | Highest SEQUENCE, then most recent timestamp wins; stable source order breaks ties |

ICS Hub polls sources independently, checks validators (ETag/Last-Modified) and
stores full snapshots transactionally in SQLite. An output is generated from
current snapshots when its URL is fetched, so absence from a **successfully
parsed complete feed** removes an event without a separate deletion mechanism.
If the same event still exists in another selected source, that copy remains.
Cancelled masters are suppressed; cancelled individual recurring occurrences
become EXDATE on the winning master. A RANGE=THISANDFUTURE cancellation is
preserved as a cancellation exception to retain its meaning.

The migration from old to new snapshot is atomic per source. Recurrence rules,
exceptions, all-day dates, VTIMEZONE components and alarms are preserved.
Only VEVENTs and their needed timezones are published, not tasks or journals.

**Important:** your calendar client determines its own refresh frequency.
Polling sources every minute does not force Outlook/Apple/Google to refresh
their subscription every minute. A valid but temporarily empty upstream
calendar is indistinguishable from an intentional empty calendar.

## Operations

```bash
sudo systemctl status ics-hub
sudo journalctl -u ics-hub -f
sudo systemctl restart ics-hub
```

Configuration: `/etc/ics-hub/hub.env`  
Persistent database: `/var/lib/ics-hub/hub.db`  
Application: `/opt/ics-hub`

Upgrade by pulling the repo and rerunning the installer. Existing credentials
and data are preserved. The installation guide describes backups and recovery.

## Security / deployment

- Admin and REST API require HTTP Basic authentication; write endpoints also
  require the custom `X-ICS-Hub: 1` header.
- Calendar URLs use randomly generated 256-bit bearer tokens; anyone with a
  URL can see that calendar. Rotate a URL if leaked.
- Incoming credentials and calendar tokens are **not encrypted on plain HTTP**.
  Port 8080 is bound to the LAN by the installer. Keep it on a trusted network
  and do not forward it directly to the internet. Use HTTPS through a reverse
  proxy or a private tunnel; disable/redact proxy access logs for calendar URLs.
- Only a trusted administrator should configure sources; the Pi can fetch
  HTTP(S) URLs reachable from its network, including internal calendar feeds.
- Calendar contents and URLs are stored unencrypted in the restricted database.
  Restrict filesystem access and protect backups.
- Access logs are disabled in the built-in server to avoid logging tokens.

## Local development / Docker

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
export ICS_HUB_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"
python -m icshub
```

Open http://127.0.0.1:8080. For Docker Compose, create a private `.env`
containing `ICS_HUB_PASSWORD=<strong password>`, then run
`docker compose up -d --build`. The provided Compose configuration binds
to loopback by default. Storage persists in the named volume.

Run tests:

```bash
python -m pytest -q
bash -n install.sh
node --check icshub/static/app.js
```

Tested in a Linux/Python environment with mocked HTTP calendar providers.
Acceptance test on your actual Pi and calendar clients remains necessary.
See the installation guides for the checklist.

## Release notes

**1.3.2** — Simplified installation and first-time administrator setup: unique persistent one-time code displayed in the terminal, browser-based setup on the trusted private LAN, no public default credentials, existing passwords preserved, automatic sudo prompts when the standalone script is launched in an interactive terminal. Manual installer upgrade from older versions required. Live acceptance of the new workflow is pending.

**1.3.1** — fixes the standalone Python virtual environment permissions that caused systemd `203/EXEC` on a fresh Pi. Repairs previous installations, checks imports under the service account, waits for the application health endpoint, adds optional local-terminal password setup, and replaces the first-login LAN error with a setup instruction page. This is a system-installer update; use the standalone installer, not Webconfig. A successful clean physical reinstall is still pending.

**1.3.0** — public MIT-licensed distribution, mandatory local first-login
password change for new Pi installations, salted password hashes, Webconfig
update search and unprivileged application-only installation, database
backup before updates, and fallback to the previous runtime if startup fails.
Existing installations must run the v1.3.0 standalone installer once to enable
the update launcher. Physical Pi acceptance remains pending.

**1.2.0** — optional all-day conversion per calendar source, applied immediately
to existing cached data in local outputs and at the next SFTP publication check.
Retains multi-day spans, timezones' calendar dates, ordinary recurrence rules
and exceptions; preserves unsupported complex recurrence with a preview warning.
Additive database migration and updated standalone installer.

**1.1.0** — optional automatic SFTP publishing, independent external subscription
links, authenticated configuration page, pinned SSH host key, atomic replacement,
digest-based uploads, persistent retry/cleanup for revoked links, and migration
that preserves existing local subscriptions. The actual host and Pi still
require acceptance testing.

**1.0.0** — first release. Automatic periodic and manual sync, snapshot
replacement, failure retention, duplicate handling, recurring cancellation
handling, SQLite persistence, admin UI, multiple secret outputs, preview,
REST API, systemd and Docker installation, and regression tests.
