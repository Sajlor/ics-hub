# ICS Hub v1.3.1 — Installation guide

## 1. Requirements

- Raspberry Pi Zero 2 W, Pi 4 or Pi 5 (64-bit Raspberry Pi OS Bookworm or newer).
- Network access to upstream calendars and the package repository during installation.
- SSH or local terminal and a user with sudo access.
- A stable IP or DNS hostname is recommended so subscription links do not change.

The software is designed for Raspberry Pi, and v1.3.0 was installed on a Pi with a permission workaround; a clean v1.3.1 installation and full acceptance remain pending. Raspberry Pi OS Desktop is not required.

## 2. Install

### Standalone installer (no GitHub login on the Pi)

Copy `ICS-Hub-v1.3.1-install.sh` to the Pi from a trusted source, then run:

```bash
bash ICS-Hub-v1.3.1-install.sh --check
sudo bash ICS-Hub-v1.3.1-install.sh
```

Internet access is required for apt and pip dependencies. The same installer
works for upgrades; take a backup first. See [standalone installer](STANDALONE.md).

### Alternative: Install from Git

Clone the public distribution repository or copy the standalone installer to your Pi.

```bash
sudo apt update
sudo apt install -y git
git clone https://github.com/Sajlor/ics-hub.git
cd ics-hub
sudo bash install.sh
```

The installer creates an unprivileged service account, copies the application
to /opt/ics-hub, creates a Python virtual environment, installs dependencies,
creates persistent storage and a local-only first-login setup password,
and enables/starts the systemd service. A reinstall preserves data and
credentials.

```bash
sudo systemctl status ics-hub
hostname -I
```

For a fresh installation without SSH, choose your web password immediately by running the installer at the Pi terminal with `--set-password`:

```bash
sudo bash ICS-Hub-v1.3.1-install.sh --set-password
```

Enter a new web password twice, then open the Pi network address printed at the end of installation. This option is restricted to fresh installations; ordinary reinstalls preserve credentials. You can also use the trusted local password-reset command below.

For first login via the browser, open a browser on the Pi at `http://127.0.0.1:8080` or open a private SSH tunnel from your computer:
`ssh -L 8080:127.0.0.1:8080 user@<pi-ip>`.
SSH uses your Raspberry Pi OS account and password, not ICS Hub credentials. Open `http://127.0.0.1:8080` and sign in as **admin / Sajl0r**.
Choose a new password of at least 12 printable ASCII characters.
The known default is not accepted over LAN or reverse-proxy connections.
After changing it, the password is stored as a salted hash in the database
and the default stops working. Existing installations keep their credentials.
Use your new password at `http://<pi-ip>:8080` on your trusted LAN, preferably
via HTTPS or the SSH tunnel.

## 3. Add a calendar

In Webconfig, choose Add source, set its display name and subscription link,
optionally a prefix such as [WRC], and a refresh interval. Save, then select
Sync. The status should change to Healthy. To discard start/end times, edit
the source and select **Convert events to all-day events**. This changes
merged output without altering the source or its cached data; deselect it to
restore the original times. Preview warns about complex recurrence that
cannot be faithfully represented as date-only events. The source must provide a complete
iCalendar snapshot, not an invitations/delta feed. A webcal:// link is
normalized to https://.

The default Merged calendar automatically includes all enabled sources.
Use Add output to select subsets. Copy a published URL and use your
calendar application's subscription by URL function. Do not simply import
the file; a static import does not remain synchronized.

For Google/Outlook cloud-side fetching, the private URL must be reachable
from their server infrastructure. LAN-only addresses may not work.
The subscriber controls its polling and may show changes with delay.

## 4. Network and password configuration

Edit locally:

```bash
sudoedit /etc/ics-hub/hub.env
sudo systemctl restart ics-hub
```

| Variable | Default installed value |
| --- | --- |
| ICS_HUB_USER | admin |
| ICS_HUB_PASSWORD | Initial setup password (obsolete after first login); existing values preserved |
| ICS_HUB_HOST | 0.0.0.0 |
| ICS_HUB_PORT | 8080 |
| ICS_HUB_DB | /var/lib/ics-hub/hub.db |

Use a strong ASCII password. After first login, the database hash overrides the environment password. To reset from a trusted local shell, run:

```bash
cd /opt/ics-hub
sudo -u icshub .venv/bin/python -m icshub.auth --db /var/lib/ics-hub/hub.db
```

 For a proxy running on the same host, change
ICS_HUB_HOST to 127.0.0.1 and proxy to port 8080. Configure TLS at the proxy.
Keep the admin interface accessible only to trusted users; a public URL for
/calendar/ can be separately routed, if needed. Do not expose cleartext
Basic auth over the public internet. Protect secret URLs from proxy logs and
avoid sharing them. ICS Hub does not perform TLS termination itself.

When administering through a correctly configured HTTPS reverse proxy,
copy the output URL from the HTTPS interface. If the subscription host differs,
replace only its origin with the externally reachable HTTPS origin.

## 5. Backup and restore

The SQLite database includes calendar data, subscription tokens, sources and
sync logs. The environment file includes the admin credential. Store both
securely, with restrictive permissions. For a simple consistent backup, stop
the service:

```bash
sudo systemctl stop ics-hub
sudo install -d -m 0700 /root/ics-hub-backup
sudo cp -a /var/lib/ics-hub/. /root/ics-hub-backup/data/
sudo cp -a /etc/ics-hub/hub.env /root/ics-hub-backup/
sudo systemctl start ics-hub
```

Restore a backup made on this version by stopping the service, moving the
existing data directory aside, recreating it with ownership icshub:icshub,
copying the backed-up data (including any SQLite WAL files) and environment
file back, checking ownership and mode, then starting the service:

```bash
sudo systemctl stop ics-hub
sudo mv /var/lib/ics-hub "/var/lib/ics-hub.before-restore-$(date +%s)"
sudo install -d -m 0700 -o icshub -g icshub /var/lib/ics-hub
sudo cp -a /root/ics-hub-backup/data/. /var/lib/ics-hub/
sudo chown -R icshub:icshub /var/lib/ics-hub
sudo install -m 0600 /root/ics-hub-backup/hub.env /etc/ics-hub/hub.env
sudo systemctl start ics-hub
```

Backups are not encrypted automatically; never publish them in Git.

## 6. Upgrade

Install v1.3.1 using the standalone installer (the permissions fix changes the system installation fingerprint). Thereafter, use Configuration → Software updates for compatible application-only releases, via HTTPS or an SSH tunnel. System/dependency changes require a standalone installer. Back up before manual upgrades:

```bash
cd ~/ics-hub
git pull --ff-only
sudo bash install.sh
```

The installer keeps the database and password. Review release notes before
upgrading. In case of failure, reinstall the previously working project
version and restore its compatible backup if necessary.

## 7. Diagnostics

```bash
sudo systemctl status ics-hub
sudo journalctl -u ics-hub -n 100 --no-pager
curl -fsS http://127.0.0.1:8080/healthz
```

- **401:** check the configured username and changed password; use the local reset command above if needed.
- **Source error:** check Pi DNS/network, HTTPS certificate and the provider
  URL. Last successful snapshot is retained; inspect its last success time.
- **Empty feed:** confirm that the source is enabled and has synced. A valid
  empty upstream feed intentionally clears its own events.
- **Calendar app still shows old event:** open Preview or fetch the ICS URL
  directly. If ICS Hub is up to date, the external client's polling/cache
  is responsible. Subscribe, do not import.
- **Port already used:** choose another port in hub.env and restart.
- **Secret URL exposed:** reset the link in Webconfig and resubscribe clients.

## 8. Acceptance checklist before production

- [ ] First boot and automatic systemd startup after reboot.
- [ ] Authenticated Webconfig and denied unauthenticated API.
- [ ] Two real upstream feeds, successful sync and a custom output.
- [ ] Add, change and delete a real event; verify source polling and merged output.
- [ ] Temporary source outage retains already synced events.
- [ ] Calendar recurrence, all-day dates and local timezones match source.
- [ ] Subscribe to a URL from each actual calendar client and measure refresh delay.
- [ ] HTTPS and network ACLs verified where external access is needed.
- [ ] Database backup / restore tested on a non-production device.

## Optional external publishing

See [SFTP publishing setup](PUBLISHING.md) to publish selected calendars externally without opening inbound ports to the Pi. Keep external publication disabled until your hosting access controls and connection have been verified.
