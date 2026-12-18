#!/usr/bin/env python3
"""Write /etc/lte-mw/lte-mw.conf from an env file. Prints no secrets."""
import os
import sys

source = sys.argv[1]
values = {}
with open(source, encoding="utf-8") as handle:
    for raw in handle:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
missing = [key for key in ("HOST", "PORT", "USERNAME", "PASSWORD") if not values.get(key)]
if missing:
    raise SystemExit("fehlende Eintraege: %s" % ", ".join(missing))

text = """# LTE-Middleware. Inform-URL leer lassen fuer den Standard-Adopt:
# die VM sucht einen Controller per Discovery (Name \"unifi\" und Multicast).
# Sonst die Inform-URL des UOS-Servers eintragen.
#
# Der GRE endet auf dem Cisco. Der Inform meldet cisco host als Endpunkt.
# [gre] remote ist die Adresse des UXG im Cisco-LAN.
# Leer lassen: die Middleware liest sie aus der Route auf dem Router.

[adopt]
inform_url =

[gre]
remote =

[cisco]
host = %s
port = %s
username = %s
password = %s
""" % (values["HOST"], values["PORT"], values["USERNAME"], values["PASSWORD"])

os.makedirs("/etc/lte-mw", exist_ok=True)
fd = os.open("/etc/lte-mw/lte-mw.conf", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as handle:
    handle.write(text)
os.remove(source)
print("config geschrieben, inform_url leer, cisco host %s" % values["HOST"])
