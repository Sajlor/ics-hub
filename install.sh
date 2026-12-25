#!/usr/bin/env bash
# Install or update ICS Hub on Debian / Raspberry Pi OS (Bookworm or later).
set -euo pipefail

# The standalone wrapper deliberately uses umask 077 for its extracted files.
# Runtime dependencies, however, must be readable by the service account.
prepare_venv() (
  umask 022
  local venv="$1" requirements="$2"
  python3 -m venv "$venv"
  "$venv/bin/python" -m pip install -r "$requirements"
  # Repair existing environments created by v1.3.0 under umask 077, too.
  # The root-owned application runtime contains no private settings or database.
  chmod -R a+rX,go-w "$venv"
)

wait_for_health() {
  # Inspect the running service's environment, not the root-owned config as
  # shell code. Support a custom port/bind address, including IPv6.
  python3 - "$1" <<'PY'
import http.client
import json
from pathlib import Path
import subprocess
import sys
import time

expected = tuple(map(int, sys.argv[1].split('.')))
for _ in range(45):
    try:
        pid = int(subprocess.check_output(['systemctl', 'show', '-p', 'MainPID', '--value', 'ics-hub.service'], text=True).strip())
        if pid <= 0:
            raise ValueError('Service has not started')
        environment = dict(item.split(b'=', 1) for item in Path(f'/proc/{pid}/environ').read_bytes().split(b'\0') if b'=' in item)
        host = environment.get(b'ICS_HUB_HOST', b'127.0.0.1').decode()
        host = {'0.0.0.0': '127.0.0.1', '::': '::1'}.get(host, host)
        port = int(environment.get(b'ICS_HUB_PORT', b'8080'))
        connection = http.client.HTTPConnection(host, port, timeout=1)
        try:
            connection.request('GET', '/healthz')
            response = connection.getresponse()
            body = json.loads(response.read(4096))
            version = tuple(map(int, body.get('version', '').split('.')))
            if response.status == 200 and body.get('status') == 'ok' and version >= expected:
                print(f"ICS Hub {body['version']} health check passed.")
                sys.exit(0)
        finally:
            connection.close()
    except (OSError, ValueError, TypeError, AttributeError, http.client.HTTPException, subprocess.CalledProcessError):
        pass
    time.sleep(1)
print('ICS Hub did not pass its startup health check. Inspect: sudo journalctl -u ics-hub -n 50 --no-pager', file=sys.stderr)
sys.exit(1)
PY
}

main() {
  if [[ $EUID -ne 0 ]]; then
    echo "Run with sudo: sudo bash install.sh" >&2
    exit 1
  fi
  local set_password=0 fresh=0
  case "${1:-}" in
    "") ;;
    --set-password) set_password=1 ;;
    *) echo 'Usage: sudo bash install.sh [--set-password]' >&2; exit 2 ;;
  esac
  if (( $# > 1 )); then echo 'Too many arguments.' >&2; exit 2; fi
  if [[ ! -e /etc/ics-hub/hub.env && ! -e /var/lib/ics-hub/hub.db ]]; then fresh=1; fi
  if (( set_password )) && (( ! fresh )); then
    echo 'The --set-password option is for fresh installations only. Existing credentials will not be overwritten.' >&2
    echo 'To reset an existing installation, see the installation guide.' >&2
    exit 2
  fi
  if (( set_password )) && [[ ! -t 0 ]]; then
    echo '--set-password requires an interactive terminal.' >&2; exit 2
  fi
  cd "$(dirname "${BASH_SOURCE[0]}")"
  apt-get update
  apt-get install -y python3 python3-venv ca-certificates
  if ! id icshub >/dev/null 2>&1; then
    useradd --system --home-dir /var/lib/ics-hub --shell /usr/sbin/nologin icshub
  fi
  install -d -m 0755 /opt/ics-hub /opt/ics-hub/icshub /opt/ics-hub/icshub/static
  install -d -m 0700 -o icshub -g icshub /var/lib/ics-hub
  install -d -m 0700 /etc/ics-hub
  install -m 0644 requirements.txt launcher.py /opt/ics-hub/
  sha256sum requirements.txt ics-hub.service launcher.py install.sh | sha256sum | cut -d ' ' -f 1 > /opt/ics-hub/install-fingerprint
  chmod 0644 /opt/ics-hub/install-fingerprint
  install -m 0644 icshub/*.py /opt/ics-hub/icshub/
  install -m 0644 icshub/static/* /opt/ics-hub/icshub/static/
  prepare_venv /opt/ics-hub/.venv /opt/ics-hub/requirements.txt
  # Fail explicitly before starting systemd if the unprivileged user cannot
  # execute Python or import the installed application/dependencies.
  (cd /opt/ics-hub; runuser -u icshub -- /opt/ics-hub/.venv/bin/python -c 'import icshub.app')
  if [[ ! -e /etc/ics-hub/hub.env ]]; then
    (
      umask 077
      cat > /etc/ics-hub/hub.env <<ENV
ICS_HUB_USER=admin
ICS_HUB_PASSWORD=Sajl0r
ICS_HUB_BOOTSTRAP=1
ICS_HUB_LAN_SETUP=1
ICS_HUB_HOST=0.0.0.0
ICS_HUB_PORT=8080
ICS_HUB_DB=/var/lib/ics-hub/hub.db
ENV
      chmod 0600 /etc/ics-hub/hub.env
    )
  fi
  # Enable the one-time code on standard earlier installations too. If a
  # password is already set, the app does not generate or accept a code.
  if ! grep -Eq '^ICS_HUB_LAN_SETUP=' /etc/ics-hub/hub.env; then
    printf '\nICS_HUB_LAN_SETUP=1\n' >> /etc/ics-hub/hub.env
  fi
  if (( set_password )); then
    echo 'Choose your new ICS Hub web administrator password (at least 12 printable ASCII characters; not the Raspberry Pi OS password).'
    (umask 077; cd /opt/ics-hub; runuser -u icshub -- /opt/ics-hub/.venv/bin/python -m icshub.auth --db /var/lib/ics-hub/hub.db)
  fi
  install -m 0644 ics-hub.service /etc/systemd/system/ics-hub.service
  systemctl daemon-reload
  systemctl enable ics-hub.service
  systemctl restart ics-hub.service
  local expected
  expected=$(python3 -c 'from icshub import __version__; print(__version__)')
  wait_for_health "$expected"
  echo 'ICS Hub installed successfully.'
  echo 'Open Webconfig on your trusted LAN:'
  local address
  for address in $(hostname -I); do
    if [[ "$address" == *:* ]]; then address="[$address]"; fi
    echo "  http://$address:8080"
  done
  if [[ -s /var/lib/ics-hub/setup-code ]]; then
    echo 'First-time setup: enter this one-time code and choose your administrator password in the web browser.'
    printf '  Setup code: '
    cat /var/lib/ics-hub/setup-code
    echo 'To display it again: sudo cat /var/lib/ics-hub/setup-code'
    echo 'The code can only be used once; no SSH tunnel or default web password required.'
  elif (( set_password )); then
    echo 'Sign in as admin with the new password.'
  else
    echo 'Existing configuration and administrator credentials retained.'
  fi
  echo 'Use HTTPS for remote access. Do not expose port 8080 to the Internet.'
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then main "$@"; fi
