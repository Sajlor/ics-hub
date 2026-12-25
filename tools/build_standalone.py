#!/usr/bin/env python3
"""Build a self-extracting ICS Hub installer with a verified embedded payload.

The target Pi requires internet for Debian/Python dependencies, but neither a
GitHub account nor a repository clone. No local configuration is packaged.
"""
import argparse
import base64
import gzip
import hashlib
import io
from pathlib import Path
import re
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[1]
# Explicit allowlist: never package runtime databases, .env, credentials or caches.
FILES = (
    "install.sh",
    "requirements.txt",
    "ics-hub.service",
    "launcher.py",
    "LICENSE",
    "NOTICE",
    "icshub/__init__.py",
    "icshub/__main__.py",
    "icshub/app.py",
    "icshub/auth.py",
    "icshub/update.py",
    "icshub/calendar.py",
    "icshub/publish.py",
    "icshub/store.py",
    "icshub/sync.py",
    "icshub/static/app.js",
    "icshub/static/index.html",
    "icshub/static/sajlor-technologies.svg",
    "icshub/static/style.css",
    "icshub/static/setup.html",
    "icshub/static/setup-code.html",
    "icshub/static/setup-required.html",
    "icshub/static/setup.js",
)

# The payload is a gzip-compressed tar archive, embedded as a quoted heredoc.
# Verify it before extraction or executing the bundled original install.sh.
TEMPLATE = r"""#!/usr/bin/env bash
# ICS Hub @VERSION@ standalone installer · SAJLOR Technologies
# Application source revision: @REVISION@
# Installs via Debian apt and pip; internet access is required.
set -euo pipefail

case "${1:-}" in
  ""|--check|--set-password) ;;
  --version)
    printf 'ICS Hub %s (source %s)\n' '@VERSION@' '@REVISION@'
    exit 0 ;;
  -h|--help)
    printf '%s\n' 'Usage: bash ICS-Hub-v@VERSION@-install.sh (will request sudo if needed)' \
      '       sudo bash ICS-Hub-v@VERSION@-install.sh --set-password (fresh install, local terminal)' \
      '       bash ICS-Hub-v@VERSION@-install.sh --check' \
      '       bash ICS-Hub-v@VERSION@-install.sh --version' \
      'For Raspberry Pi OS (64-bit), Bookworm or newer. Internet required.'
    exit 0 ;;
  *) echo 'Unknown option; use --help.' >&2; exit 2 ;;
esac
if (( $# > 1 )); then echo 'Too many arguments.' >&2; exit 2; fi
if [[ "${1:-}" != --check && $EUID -ne 0 ]]; then
  if [[ -t 0 ]] && command -v sudo >/dev/null; then
    echo 'ICS Hub installation requires administrator privileges.'
    exec sudo -- bash "$(realpath -- "$0")" "$@"
  fi
  echo 'Open this installer in a terminal, or run sudo bash on it (use --check to verify only).' >&2
  exit 1
fi

for cmd in mktemp base64 sha256sum tar bash; do
  command -v "$cmd" >/dev/null || { echo "Missing required command: $cmd" >&2; exit 1; }
done
umask 077
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
payload="$work/ics-hub.tar.gz"

decode_payload() {
  base64 --decode <<'ICS_HUB_PAYLOAD'
@PAYLOAD@
ICS_HUB_PAYLOAD
}

echo 'SAJLOR Technologies — ICS Hub @VERSION@'
decode_payload > "$payload"
printf '%s  %s\n' '@SHA256@' "$payload" | sha256sum --check --status || {
  echo 'Embedded payload checksum failed. Obtain a fresh installer.' >&2; exit 1;
}
mkdir "$work/source"
tar --extract --gzip --file "$payload" --directory "$work/source" --no-same-owner --no-same-permissions
bash -n "$work/source/install.sh"
if [[ "${1:-}" == --check ]]; then
  echo 'Embedded package checksum, extraction and installer syntax verified.'
  exit 0
fi
if ! command -v apt-get >/dev/null || ! command -v systemctl >/dev/null; then
  echo 'Requires Raspberry Pi OS / Debian with apt and systemd.' >&2
  exit 1
fi
echo 'Installing/updating ICS Hub. Existing settings and database are retained.'
bash "$work/source/install.sh" "$@"
echo 'Installation finished.'
"""

def build(output, revision):
    version_text = (ROOT / "icshub/__init__.py").read_text()
    match = re.search(r'^__version__\s*=\s*["\'](\d+\.\d+\.\d+)["\']', version_text, re.M)
    if not match:
        raise ValueError("Cannot determine application version")
    version = match.group(1)
    if not re.fullmatch(r"[a-f0-9]{40}|unknown", revision):
        raise ValueError("Expected a 40-character Git revision or 'unknown'")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for name in FILES:
            source = ROOT / name
            if not source.is_file() or source.is_symlink():
                raise ValueError(f"Missing regular package file: {name}")
            data = source.read_bytes()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755 if name == "install.sh" else 0o644
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            archive.addfile(info, io.BytesIO(data))
    compressed = gzip.compress(buf.getvalue(), compresslevel=9, mtime=0)
    content = (TEMPLATE.replace("@VERSION@", version)
               .replace("@REVISION@", revision)
               .replace("@SHA256@", hashlib.sha256(compressed).hexdigest())
               .replace("@PAYLOAD@", base64.encodebytes(compressed).decode("ascii").rstrip()))
    output = output or ROOT / "dist" / f"ICS-Hub-v{version}-install.sh"
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="\n") as file:
        file.write(content)
    output.chmod(0o755)
    print(output.resolve())
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Output script path (defaults to dist/)")
    parser.add_argument("--source-commit", help="Verified application source commit")
    args = parser.parse_args()
    revision = args.source_commit
    if not revision:
        result = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"],
                                text=True, capture_output=True)
        revision = result.stdout.strip() if result.returncode == 0 else "unknown"
    build(args.output, revision)


if __name__ == "__main__":
    main()
