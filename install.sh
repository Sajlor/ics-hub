#!/usr/bin/env bash
# Install or update ICS Hub on Debian / Raspberry Pi OS (Bookworm or later).
set -euo pipefail
if [[ $EUID -ne 0 ]]; then
  echo "Run with sudo: sudo bash install.sh" >&2
  exit 1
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
python3 -m venv /opt/ics-hub/.venv
/opt/ics-hub/.venv/bin/python -m pip install -r /opt/ics-hub/requirements.txt
if [[ ! -e /etc/ics-hub/hub.env ]]; then
  umask 077
  cat > /etc/ics-hub/hub.env <<ENV
ICS_HUB_USER=admin
ICS_HUB_PASSWORD=Sajl0r
ICS_HUB_BOOTSTRAP=1
ICS_HUB_HOST=0.0.0.0
ICS_HUB_PORT=8080
ICS_HUB_DB=/var/lib/ics-hub/hub.db
ENV
  chmod 0600 /etc/ics-hub/hub.env
fi
install -m 0644 ics-hub.service /etc/systemd/system/ics-hub.service
systemctl daemon-reload
systemctl enable ics-hub.service
systemctl restart ics-hub.service
systemctl is-active --quiet ics-hub.service
echo "ICS Hub installed. Open http://<pi-ip>:8080 on the trusted LAN."
echo "Fresh installation: first login admin / Sajl0r from localhost or SSH tunnel, then change the password."
echo "From your computer: ssh -L 8080:127.0.0.1:8080 user@<pi-ip>"
echo "Open http://127.0.0.1:8080 while that connection is active. Existing admin passwords remain unchanged."
echo "Use HTTPS for remote access. Do not expose port 8080 to the Internet."
