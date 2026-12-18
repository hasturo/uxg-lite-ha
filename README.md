# LTE-Middleware

Die Middleware simuliert gegenüber einem UniFi-Network- oder UniFi-OS-Server ein UniFi-5G-Backup und steuert darüber einen Cisco-IOS-LTE-Router. Der Router ist der GRE-Endpunkt. Die Middleware übernimmt nur Inform, Adoption und die Konfiguration des Routers.

## Einsatzzweck

Ein UniFi-Gateway behält sein normales WAN. Fällt das aus, schickt der Server den Verkehr in einen GRE zum Backup-Gerät. Ein echter UniFi-5G-Backup wäre dieses Gerät selbst. Hier meldet sich die Middleware als dieses Gerät an und legt den Tunnel auf einem vorhandenen Cisco-LTE-Router an. Die SIM bleibt demand-dialed. Der Idle-Timeout des Routers wird nicht angefasst.

## Ablauf

1. Die Middleware sendet Informs an den UniFi-Server. Als Geräteadresse meldet sie die LAN-Adresse des Cisco, nicht die Adresse des Rechners, auf dem sie läuft.
2. Im Server erscheint das Gerät als U5G Backup. Dort wird es adoptiert. Weitere Servereinstellungen sind dafür nicht nötig. Der Server vergibt die innere GRE-Adresse.
3. Die Middleware liest diese Adresse aus der Provision und schreibt den GRE auf dem Cisco. Quelle ist `GigabitEthernet0`, Ziel ist die Adresse des UniFi-Gateway im Cisco-LAN. Das vom Server vergebene Netz wird auf dem Tunnel adressiert, in die bestehende NAT-Liste und in die Dialer-Liste aufgenommen und mit `write memory` gespeichert.

Ist in der Config keine Inform-URL gesetzt, sucht die Middleware den Controller per Discovery. Sonst wird die eingetragene URL verwendet.

## Bestand

| Datei | Aufgabe |
| --- | --- |
| `lte-mw/lte-mw.py` | Inform, Lesen der Server-Provision, Konfiguration des Cisco |
| `lte-mw/lte-mw.conf.example` | Config ohne Passwort |
| `lte-mw/lte-mw.service` | systemd-Unit, startet das Programm nicht von selbst |
| `lte-mw/build-conf.py` | Schreibt `/etc/lte-mw/lte-mw.conf` aus einer Env-Datei |
| `lte-mw/install-on-vm.sh` | Installiert `unifi-gateway` 0.3.0 und die Middleware, lässt den Dienst gestoppt |

Zugangsdaten liegen nur in der Config auf dem Zielrechner, Modus `600`. Die Beispieldatei enthält kein Passwort.

## Voraussetzungen

- Rechner mit Python 3 im LAN des UniFi-Servers, root für Schnittstelle und Dienst
- [unifi-gateway](https://github.com/amd989/unifi-gateway) 0.3.0, wird vom Installationsskript geholt
- Cisco IOS mit Telnet, Benutzer der Privilege-Stufe 15
- Ein bereits adoptiertes UniFi-Gateway auf derselben Site. Dessen Adresse im Cisco-LAN ist das andere Tunnelende

## Einsatz

Beispielconfig nach `/etc/lte-mw/lte-mw.conf` legen und das Cisco-Passwort eintragen. `inform_url` leer lassen oder auf den Inform-Port des Servers setzen. `remote` leer lassen, wenn die Middleware die Gateway-Adresse aus der Route auf dem Router lesen soll.

```text
sudo install -m 755 lte-mw/lte-mw.py /usr/local/bin/lte-mw
sudo install -m 644 lte-mw/lte-mw.service /etc/systemd/system/lte-mw.service
sudo systemctl daemon-reload
sudo systemctl start lte-mw
sudo journalctl -u lte-mw -f
```

Im Server das Gerät **U5G Backup** adoptieren. `sudo lte-mw status` zeigt den gemeldeten Endpunkt, die vom Server vergebene Tunneladresse und ob sie auf dem Router angewendet wurde.

Auf dem Cisco entsteht dabei `Tunnel1` mit der vom Server vergebenen Adresse, NAT-inside und je einem Eintrag in den Zugriffslisten 110 und 120 für dieses Netz. Eine schon vorhandene Hilfsroute aus einem Laborversuch auf `10.255.255.1` wird entfernt.
