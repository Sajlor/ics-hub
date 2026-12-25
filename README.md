# ICS Hub

**Self-hosted calendar aggregation for Raspberry Pi and Linux**  
SAJLOR Technologies · v1.3.2 · [MIT license](LICENSE) · [Brand notice](NOTICE)

Combine several iCalendar feeds into one subscription, or publish a different
calendar for each audience. For example, combine work and travel on your own
devices while sharing only travel dates with a team. Change the sources later
without asking everyone to subscribe again.

[Install in English](docs/INSTALLATION.en.md) · [Installera på svenska](docs/INSTALLATION.md) · [Publish over HTTPS](docs/PUBLISHING.md) · [Technical guide and API](docs/TECHNICAL.md)

## Choose how to deliver calendars

| | Local subscription | External subscription |
| --- | --- | --- |
| Where the client connects | ICS Hub on your network | A separate HTTPS host |
| How changes arrive | The Pi assembles events from stored snapshots on request | The Pi uploads changed snapshots over SFTP |
| What you need | A stable address reachable by the calendar client | An HTTPS directory and SFTP with atomic file replacement |
| When the Pi is offline | The client cannot fetch an update | The last uploaded calendar stays available |

Both options use independent subscription links. **Anyone with a link can read
the calendar.** External hosting can expose the full link in access logs and
retain files in backups. Review [publishing and privacy](docs/PUBLISHING.md)
before enabling uploads. Keep the administration interface off the public internet.

## Install on Raspberry Pi

Use 64-bit Raspberry Pi OS Lite or Desktop (Bookworm or later), a user with
sudo access and an internet connection for dependencies. Pick one installation method.

### Standalone installer

Download the [v1.3.2 shell installer](https://raw.githubusercontent.com/Sajlor/ics-hub/main/releases/ICS-Hub-v1.3.2-install.sh)
or extract it from the [ZIP package](https://raw.githubusercontent.com/Sajlor/ics-hub/main/releases/ICS-Hub-v1.3.2.zip).
In the directory containing the script on your Pi, run the integrity check.
Continue only if it succeeds.

```bash
bash ICS-Hub-v1.3.2-install.sh --check
sudo bash ICS-Hub-v1.3.2-install.sh
```

See [standalone installation](docs/STANDALONE.md) for package details.

### Install from Git

```bash
git clone https://github.com/Sajlor/ics-hub.git
cd ics-hub
sudo bash install.sh
```

### First sign-in

Open the Webconfig address printed by the installer. On a fresh v1.3.2
installation, enter the one-time setup code and choose a password of 12–256
printable ASCII characters. Sign in as **admin**. If you lose the unused code,
run `sudo cat /var/lib/ics-hub/setup-code` on the Pi. Existing installations
keep their administrator password.

Plain HTTP exposes credentials on the network. Only use direct setup on a
trusted private LAN or localhost. Use HTTPS or an [SSH tunnel](docs/PUBLISHING.md#administration)
for remote administration. Never forward port 8080 to the internet.

## Create your first subscription

1. Under **Calendars → Add source**, paste a subscription URL, name the source
   and choose a refresh interval from 1 to 1440 minutes.
2. Select **Sync** and check the synchronization log for a successful fetch.
3. Under **Published calendars**, choose **Add output** and select the sources
   you want to share. The default output includes every enabled source,
   including sources added later.
4. Choose **Preview** to check the event titles and dates. The preview shows
   recurrence rules without expanding each occurrence.
5. Copy the local subscription URL into your calendar app’s subscription
   dialog. Importing a downloaded file creates a one-time copy.
6. For access outside your network, follow the [SFTP guide](docs/PUBLISHING.md)
   and use the separate **External subscription URL** after upload.

## What has been verified

On a physical Raspberry Pi running v1.3.1, a Git installation passed its
startup check. A synthetic event reached Apple Calendar on iPhone via SFTP
and HTTPS. After a manual source sync, the publisher replaced the file
automatically and the existing subscription showed the revised event.
Revoking the test link returned HTTP 404. A live subscription was also confirmed.

The v1.3.2 release changes installation and first sign-in. Its automated tests
and package checks passed. Physical first-run testing of that version remains
open. See the [installation checklist](docs/INSTALLATION.en.md#8-acceptance-checklist-before-production)
for checks on your own device.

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
| Source disabled/deleted | Excluded locally, then on the next successful external publication |
| Source URL changed | Old snapshot is cleared; next successful fetch populates the new source |
| Duplicate UID/recurrence ID | Highest SEQUENCE, then most recent timestamp wins; stable source order breaks ties |

ICS Hub polls sources independently, checks validators (ETag/Last-Modified) and
stores full snapshots transactionally in SQLite. A local output is generated from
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

Back up the database before upgrading. Moving to v1.3.2 requires the installer.
See [updates and recovery](docs/UPDATES.md) for compatible Webconfig updates.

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

Open http://127.0.0.1:8080. Use the generated environment password to sign in as admin. For Docker Compose, create a private `.env`
containing `ICS_HUB_PASSWORD=<strong password>`, then run
`docker compose up -d --build`. The provided Compose configuration binds
to loopback by default. Storage persists in the named volume.

Run tests:

```bash
python -m pytest -q
bash -n install.sh
node --check icshub/static/app.js
```

## Release history

| Version | Main changes |
| --- | --- |
| 1.3.2 | One-time setup code on trusted private networks and interactive sudo prompts |
| 1.3.1 | Service account permissions, startup health check and local password setup |
| 1.3.0 | First-login password setup, application updates and startup fallback |
| 1.2.0 | Optional all-day conversion for individual calendar sources |
| 1.1.0 | SFTP publishing, independent external subscriptions and revocation cleanup |
| 1.0.0 | Calendar merging, synchronization, Webconfig, REST API and Docker support |

## License

The [MIT license](LICENSE) covers software and documentation. The bundled
[SAJLOR Technologies artwork](icshub/static/sajlor-technologies.svg) and brand
are subject to [NOTICE](NOTICE). Third-party dependencies retain their own licenses.
