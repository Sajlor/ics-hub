# Standalone installer

The generated ICS Hub installer is a single self-extracting shell script
containing the application source, static UI assets, systemd unit, dependency
list and the regular `install.sh`. No Git clone, GitHub credentials or
additional app archive is required on the Pi. Internet is required for apt
and pip downloads. Target: Raspberry Pi OS 64-bit (Bookworm or newer), or a
compatible Debian system with systemd. The standalone script is not a fully
offline package.

## Install on the Pi

Transfer the installer to your home directory (USB, SCP or SFTP).

```bash
bash ICS-Hub-v1.3.1-install.sh --check
sudo bash ICS-Hub-v1.3.1-install.sh
```

The check verifies the embedded archive's SHA-256 integrity, extraction and
the bundled installer's Bash syntax without running installation commands.
This is a corruption check, not a digital signature. Only run an installer
obtained from a trusted source; the installer runs with root privileges.

For a fresh installation with no SSH access, choose a private web password at the Pi terminal:

```bash
sudo bash ICS-Hub-v1.3.1-install.sh --set-password
```

After the installer confirms the health endpoint, open the Pi network address and sign in using admin and your new password. This option accepts only fresh installations, while normal upgrades preserve credentials. The local terminal reset in the [installation guide](INSTALLATION.en.md#4-network-and-password-configuration) works after installation as well.

For first login via the browser use the Pi localhost browser or a private SSH tunnel:
`ssh -L 8080:127.0.0.1:8080 user@<pi-ip>` (the Pi OS username/password, not your ICS Hub credentials). Open
`http://127.0.0.1:8080` and log in as **admin / Sajl0r**; change the password
before entering Webconfig. After setup the default stops working. Existing
passwords are preserved. Never expose HTTP port 8080 to the public internet.

## Upgrade

Back up your database and environment file as described in the
[installation guide](INSTALLATION.en.md#5-backup-and-restore), transfer
the new standalone script and run it using sudo bash. The existing installer
preserves the database under /var/lib/ics-hub and the admin environment file
under /etc/ics-hub; the service is updated and restarted.
SFTP settings remain in the database, and a fresh install has external publishing disabled.
The standalone root installer has no automatic rollback; application-only GUI updates use a separate unprivileged launcher and startup fallback.

## Build a new standalone installer

From a clean checkout of the intended release:

```bash
python3 tools/build_standalone.py
```

This emits `dist/ICS-Hub-v<version>-install.sh`; an explicit
`--output /path/to/installer.sh` is supported. It embeds the detected version,
Git revision (or `unknown`) and archive checksum. The build uses an explicit
allowlist of runtime files, never local databases, secrets, caches or .env.
Build from a clean checkout to ensure the recorded source commit matches
the bundled contents.

Test on a Linux system with Bash and GNU core utilities:

```bash
python3 -m unittest discover -s tests -p test_standalone.py -v
bash dist/ICS-Hub-v1.3.1-install.sh --check
```

The v1.3.1 installer repairs inaccessible virtual environment permissions and checks imports as the service user, then verifies the actual HTTP health endpoint before printing success.

The packaging tests verify byte-exact archive contents, deterministic output,
syntax, embedded checksum/extraction and rejection of corruption. Actual
installation and update on Raspberry Pi hardware still need acceptance tests.
