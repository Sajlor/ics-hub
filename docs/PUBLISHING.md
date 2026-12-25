# External publishing (SFTP)

ICS Hub can push merged, static ICS snapshots to a separate HTTPS web host.
The Pi makes outbound SFTP connections; no incoming NAT rule, public admin
interface or HTTP reverse proxy on the Pi is required.

## Setup

1. Use a dedicated SFTP account and directory for ICS Hub where the host permits
   scoped credentials. Do not share the directory with unrelated applications.
   Provision the HTTPS webroot with directory listing and public access disabled
   initially. Confirm the exact SFTP directory from the host's file manager.
2. Obtain the server's SHA256 SSH host-key fingerprint from a trusted source
   independent of the connection. Verify it with the provider. ICS Hub rejects
   mismatches before password authentication and never accepts unknown keys.
3. Open **Configuration → SFTP publishing**. Use HTTPS for the admin interface,
   or forward the local port via SSH from a trusted computer:

   ```bash
   ssh -L 8080:127.0.0.1:8080 user@your-pi
   ```

   Open `http://127.0.0.1:8080` on that computer. Enter the SFTP server, port,
   username, password, verified fingerprint, dedicated remote directory and
   matching HTTPS directory URL. Use no trailing filename in either directory.
4. Save with automatic publishing **disabled**. Click **Test connection**.
   The test writes two synthetic files, verifies atomic replacement and removes
   both. A host without POSIX atomic rename support is not supported.
5. On the web host, verify HTTPS, disabled directory listing, token-only ICS
   requests, no access to dotfiles or upload temporary files, content type
   `text/calendar`, no indexing and non-caching responses. Use only a
   synthetic feed for any public test. Check that the host can avoid logging
   secret URLs and that its retention/backups and access controls are acceptable
   for the calendar contents. Do not expose private calendars until these
   checks pass.
6. Confirm hosting safeguards in the form and enable automatic external
   publishing. Then edit each desired output under **Calendars**, select
   **Publish this calendar externally using SFTP**, and save. No output is
   selected by default. Click **Publish / clean up now** or wait for the next
   scheduled check. Copy its **External subscription URL** only after successful
   upload. The HTTPS URL is not probed automatically by the Pi.

For a shared hosting deployment, use a dedicated ICS subdomain and
calendar folder only. Retain the staging access block until the host-side
acceptance checks are complete. The software does not change hosting rules.

## Example Apache rules (review before using)

This example assumes the dedicated webroot serves `/calendar/`. It requires
Apache rewrite, headers and MIME modules and appropriate AllowOverride support.
It is not a tested one.com configuration; do not replace a staging deny rule
with this file until checked on the actual host using synthetic content only.
A server/CDN may need equivalent restrictions outside Apache.

```apacheconf
Options -Indexes
RewriteEngine On
RewriteCond %{HTTPS} !=on
RewriteRule ^ - [R=404,L]
RewriteCond %{REQUEST_METHOD} !^(GET|HEAD)$ [OR]
RewriteCond %{REQUEST_URI} !^/calendar/[A-Za-z0-9_-]{43}\.ics$
RewriteRule ^ - [R=404,L]
Header always set Cache-Control "private, no-store"
Header always set X-Robots-Tag "noindex, nofollow"
Header always set Referrer-Policy "no-referrer"
Header always set X-Content-Type-Options "nosniff"
AddType text/calendar .ics
```

Validate HTTP and HTTPS behavior, headers, an unknown token, a real synthetic
token, directory URL, dotfiles, directory listing and unsupported methods.
A robots directive is not access control. The URLs are bearer secrets.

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
- No real provider credentials, live one.com transfer, physical Pi timing or
  calendar-client HTTPS ingestion were tested in development.
