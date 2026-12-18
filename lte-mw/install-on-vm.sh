#!/bin/bash
set -eu
export DEBIAN_FRONTEND=noninteractive
if ! dpkg -s unifi-gateway >/dev/null 2>&1; then
  curl -fsSL -o /tmp/unifi-gateway.deb https://github.com/amd989/unifi-gateway/releases/download/v0.3.0/unifi-gateway_0.3.0-1_amd64.deb
  apt-get install -y /tmp/unifi-gateway.deb
  rm -f /tmp/unifi-gateway.deb
fi
install -m 755 /tmp/lte-mw.py /usr/local/bin/lte-mw
install -m 644 /tmp/lte-mw.service /etc/systemd/system/lte-mw.service
python3 /tmp/build-conf.py /tmp/telnet-credentials.env
rm -f /tmp/lte-mw.py /tmp/lte-mw.service /tmp/build-conf.py
systemctl daemon-reload
systemctl disable --now unifi-gateway.service >/dev/null 2>&1 || true
systemctl mask unifi-gateway.service >/dev/null 2>&1 || true
systemctl disable lte-mw.service
systemctl is-enabled lte-mw.service || true
test -x /usr/local/bin/lte-mw
test -f /etc/lte-mw/lte-mw.conf
echo INSTALL-OK
