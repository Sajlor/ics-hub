# Publish calendars over HTTPS

ICS Hub uploads selected calendars from the Pi to a separate web host over
SFTP. Subscribers fetch static files from that host over HTTPS. The Pi needs
outbound access only. Keep Webconfig and its API on a trusted network.

## Decide whether link-based access fits

Each external calendar has a separate random 43-character token in its path.
Anyone who obtains the URL can read the calendar without signing in. The URL
is shared by all subscribers to that output. Revoking it affects everyone.

Before publishing, check who can read server, proxy and analytics logs,
whether full paths can be redacted, and how long files and logs are retained.
HTTPS protects traffic in transit. Cache and indexing headers do not prevent
server logging, forwarding or backups. If your data requires individual
authentication or your host cannot meet your retention requirements, keep
external publishing off. Never share real links with online testing tools.

## Administration

Use HTTPS or run this command on the computer where you use the browser.
Replace `user` and `pi-host` with your Pi login and hostname.

```bash
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18080:127.0.0.1:8080 user@pi-host
```

Leave the terminal open. Sign in at http://127.0.0.1:18080 with the Webconfig
administrator account. The tunnel can stay silent while connected. Close it
with Ctrl+C after setup. Scheduled SFTP transfers run independently on the Pi.

## Set up the destination

1. Use a dedicated subdomain and a directory reserved for calendar files.
   Prefer credentials scoped to that directory. Start with public access
   blocked. Check the SFTP path in the host's file manager.
2. Obtain the SSH host key's SHA-256 fingerprint independently from the host
   operator or a validated DNSSEC SSHFP record for the exact hostname and key
   algorithm. A key scan alone cannot establish trust. Stop on any mismatch.
3. In **Configuration → SFTP publishing**, enter server, port, username,
   password and fingerprint. Pair the remote directory with the corresponding
   HTTPS directory, for example `/path/to/webroot/calendar` and
   `https://calendar.example.org/calendar/`. Omit filenames.
4. Save with automatic publishing disabled. Select **Test connection**.
   The Pi checks authentication, writes synthetic files, tests atomic
   replacement and cleans up. A host without POSIX atomic rename is unsuitable.
   This test does not check the public URL.
5. Check every output's external selection before enabling uploads. A previous
   selection can survive a global disable. Clear all real selections during testing.

## Configure the web host

The following example assumes a dedicated Apache webroot containing only
`calendar/` and the access rules. It requires rewrite, headers and MIME
support and permission to override these settings. Keep a copy of the previous
rules outside the webroot. Never apply this catch-all policy to a shared website.

Start with these staging rules in the root `.htaccess` file.

```apacheconf
RewriteEngine On
RewriteRule ^ - [R=404,L]
```

Test with a disposable event and an otherwise empty directory. To limit the
first test to a single file, replace both occurrences of `[A-Za-z0-9_-]{43}`
below with its exact 43-character test identifier. Confirm the results before
installing the general rule. If your proxy terminates TLS, verify how the origin
determines HTTPS. Never trust a client-supplied forwarding header directly.

```apacheconf
Options -Indexes
RewriteEngine On
RewriteCond %{HTTPS} =on
RewriteCond %{REQUEST_METHOD} ^(GET|HEAD)$
RewriteCond %{QUERY_STRING} ^$
RewriteCond %{REQUEST_URI} ^/calendar/[A-Za-z0-9_-]{43}[.]ics$
RewriteRule ^calendar/[A-Za-z0-9_-]{43}[.]ics$ - [L]
RewriteRule ^ - [R=404,L]
Header always set Cache-Control "private, no-store"
Header always set X-Robots-Tag "noindex, nofollow"
Header always set Referrer-Policy "no-referrer"
Header always set X-Content-Type-Options "nosniff"
AddType text/calendar .ics
```

These rules match filenames. Any matching file placed in this directory can be
served, including files recovered from an old backup. Keep unrelated files out.

## Verify with synthetic data

Use only a disposable test URL for these checks, especially the plain HTTP
request. Enter it at the prompt so it stays out of shell history.

```bash
read -r test_url
curl -sSI "$test_url"
curl -sS "$test_url"
curl -sSI "http://${test_url#https://}"
curl -sS -X POST -o /dev/null -w '%{http_code}\n' "$test_url"
unset test_url
```

| Request | Expected result |
| --- | --- |
| HTTPS HEAD for the test file | 200, `text/calendar`, private/no-store, noindex/nofollow, no-referrer and nosniff |
| HTTPS GET for the test file | One complete calendar containing the expected synthetic event |
| Plain HTTP HEAD or HTTPS POST | Denied, with no calendar content |
| Directory, unknown token, query suffix, dotfile or temporary file | 403 or 404, no listing or file content |

If a check fails, restore the staging block and investigate before continuing.
Remove the fixture after the checks. Repeat the checks against the final rules.

## Test the complete subscription

1. Create a test source containing one fictitious event. Use **Add output**
   to include only that source. Check **Preview** and the selection count.
   Remember that the default local calendar includes all enabled sources.
2. Once hosting safeguards are verified, confirm them in Configuration,
   enable automatic publishing and select **Publish this calendar externally
   using SFTP** for the test output. Wait for the next check or select
   **Publish / clean up now**.
3. Copy the **External subscription URL** after upload. In Apple Calendar on
   iPhone, choose **Calendars → Add Calendar → Add Subscription Calendar**.
   Subscribe and verify the event. Other clients have their own refresh schedules.
4. Change the event title in the source, keep the event UID and increment SEQUENCE. Sync
   the source. Check Preview, the last remote update and the existing phone
   subscription in that order. The revised event should replace the original.
5. Turn off external publication for the test output. Wait for zero pending
   revocations and verify that the old URL returns 404 while the host is online.
   Remove the test input and select only the intended live outputs.

## Recovery

If a subscription stops updating, compare the source's last successful sync,
output preview, last upload and client refresh time. A successful upload alone
does not confirm that a subscriber has fetched the change.

Before restoring a hosting backup, block public access. Compare restored files
with currently authorized outputs and remove stale copies. Republish current
snapshots, check that revoked files are absent and then restore access. Verify old URLs still return 404.
If a URL leaks, revoke it and distribute the replacement privately.

## Operation

- In v1.2.0, per-source all-day conversion also applies to external feeds; changing the option schedules a new publication check without rotating links.
- The publisher checks every 30 seconds by default (configurable 15–3600).
  It merges from current stored snapshots and uploads only changed content
  using a digest. **Publish / clean up now** forces an upload and retry.
- External tokens are independent of local subscription tokens. Files are
  written to hidden temporary names and atomically replaced on the host;
  an interrupted write must not damage the previous good file.
- Turning off an output, deleting an output, resetting its link, or disabling
  global publishing records remote removal work. The cleanup ledger survives
  restart and retries even when automatic uploads are off. Old external URLs
  are not reused. Global disable preserves per-output selections but rotates
  their external tokens; re-enabling requires replacing subscriber links.
- Complete cleanup before changing host, account, directory or public base
  URL. A changed destination requires a new password. Credential or host-key
  changes invalidate the successful connection test; save disabled, then
  retest. Never paste passwords or tokens into Git, issue trackers or logs.
- The admin page shows connection verification, successfully uploaded selected
  calendars, pending revocations and the last publisher result. A test failure
  is not proof of revocation. A failed transfer can leave a former calendar
  readable, potentially indefinitely while the host is unreachable. If urgent,
  use the hosting control panel to deny access and remove the affected files.
  Revocation cannot retract events a subscriber has already downloaded.
- SFTP credentials are stored in the restricted local SQLite database, **not
  encrypted at rest**. Restrict Pi access, use a dedicated account if supported,
  and protect/cycle credentials and backups. Passwords are never returned by
  the API. External HTTPS requests are served by the host, whose privacy and
  logging are separate from ICS Hub.

## Field verification

A Raspberry Pi running v1.3.1 passed pinned SFTP authentication, write,
atomic replacement and cleanup on shared hosting. Tests with a single-file
exception confirmed the response headers and rejected HTTP HEAD and HTTPS
POST. The general rule served a Pi-generated subscription to Apple Calendar
on iPhone. The client received an event revision at the same URL. Revocation
removed the remote file and subsequent requests returned 404. Repeat the
checks for your own host, client and software version.
