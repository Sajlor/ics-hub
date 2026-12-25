# Release and update workflow

ICS Hub's public distribution is https://github.com/Sajlor/ics-hub. The
software and docs are under MIT; the bundled SAJLOR artwork is subject to
NOTICE.

## On a managed Raspberry Pi

Install v1.3.2 using the standalone installer or install.sh (previous versions need a manual install for the new setup workflow). Open
Configuration → Software updates. **Search for updates** reads the latest
public manifest. **Install update** is enabled only for compatible newer
releases, and requires HTTPS or a private SSH tunnel. The UI restarts the
systemd service briefly and checks the new application version. No GitHub
credentials are necessary. Docker/manual deployments use their normal update
method.

App files are downloaded from the fixed distribution repository at the
published commit and checked against the trusted HTTPS manifest's per-file
SHA-256 digests. The updater does not run shell commands from the network,
install OS/Python dependencies or gain root rights; the existing service
account stages the runtime and a consistent private SQLite backup. A new
runtime that fails before startup confirmation falls back to the previous
application on the subsequent systemd restart. This is not a database
rollback: use a compatible backup when necessary. Only install releases
from the official distribution. The manifest is trusted over HTTPS; it is
not an independently signed release.

## Publish a reviewed application release

1. Increment the version, review changes and test the source and packaging.
2. Commit reviewed public source, excluding private data, configuration,
   development history and unrelated projects.
3. Build the installer and manifest against the exact *public source commit*:

   ```bash
   python3 tools/build_standalone.py --source-commit <public-sha> --output releases/ICS-Hub-vX.Y.Z-install.sh
   python3 tools/build_update_manifest.py --source-commit <public-sha>
   ```

4. Verify the installer and manifest files match that commit. Publish the
   versioned installer and releases/latest.json together in a subsequent
   commit (the manifest must reference the earlier exact source commit).
5. Verify the public release channel and update tests. Changes to requirements,
   systemd unit, launcher or installer change the compatibility fingerprint;
   existing installations then report that a standalone upgrade is required.

## Verification scope

The update launcher was introduced in v1.3.0. The v1.3.1 Git installation
and service startup passed on a physical Pi. An in-place Webconfig upgrade
with restart and the v1.3.2 first-run workflow still need hardware verification.
Documentation-only commits leave the release manifest and versioned packages
pinned to their original source.
