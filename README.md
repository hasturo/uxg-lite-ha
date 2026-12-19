# Config Proxy

The config proxy presents itself to a UniFi Network or UniFi OS server as a UniFi 5G backup. It takes the configuration the server assigns to that backup and writes the matching setup onto a Cisco IOS LTE router. The router is the GRE endpoint. The proxy handles inform, adoption, and the router configuration.

## Purpose

A UniFi gateway keeps its normal WAN. If that WAN fails, the server sends traffic through a GRE tunnel to the backup device. A real UniFi 5G Backup would be that device. Here the config proxy registers as that device and builds the tunnel on an existing Cisco LTE router. The SIM stays demand-dialed. The router idle timeout is left unchanged.

## Flow

1. The config proxy sends informs to the UniFi server. It reports the Cisco LAN address as the device address, not the address of the machine it runs on.
2. The device appears on the server as U5G Backup and is adopted there. No further server settings are required for that. The server assigns the inner GRE address.
3. The config proxy reads that address from the provision and writes the GRE on the Cisco. The tunnel source is `GigabitEthernet0`. The destination is the UniFi gateway address on the Cisco LAN. The network assigned by the server is addressed on the tunnel, added to the existing NAT list and the dialer list, and saved with `write memory`.

If the config has no inform URL, the config proxy looks for the controller by discovery. Otherwise it uses the configured URL.

## Contents

| File | Role |
| --- | --- |
| `lte-mw/lte-mw.py` | Inform, read the server provision, configure the Cisco |
| `lte-mw/lte-mw.conf.example` | Config without a password |
| `lte-mw/lte-mw.service` | systemd unit; it does not start the program by itself |
| `lte-mw/build-conf.py` | Writes `/etc/lte-mw/lte-mw.conf` from an env file |
| `lte-mw/install-on-vm.sh` | Installs `unifi-gateway` 0.3.0 and the config proxy, and leaves the service stopped |

Credentials live only in the config on the target machine, mode `600`. The example file contains no password.

## Requirements

The setup needs all of these at the same time:

- A server that runs the config proxy. It needs Python 3, root for the helper interface and the service, and reachability to the UniFi OS server, the UniFi gateway, and the Cisco.
- A UniFi OS or UniFi Network server on which the real gateway is already adopted.
- A real UniFi gateway on the same site. It keeps its WAN and is the other end of the GRE. Its address on the Cisco LAN is the tunnel destination.
- A working Cisco LTE router with a SIM card installed, Telnet, and a user at privilege level 15. The SIM stays demand-dialed.
- The [unifi-gateway](https://github.com/amd989/unifi-gateway) 0.3.0 package on the proxy server. The real gateway does not replace this package. `lte-mw` does not speak the UniFi protocol itself: inform, adoption, and reading the server provision go through `/usr/bin/unifi-gateway`. Without that program, no U5G Backup appears and the Cisco receives no tunnel address. The install script fetches the package. The package service stays off; `lte-mw` starts the program with its own config.

## Credits

Inform and adoption use [unifi-gateway](https://github.com/amd989/unifi-gateway), the UniFi gateway emulator by Alejandro Mora. License: MIT, Copyright (c) 2026 Alejandro Mora. This repository does not contain that program; it is installed on the server.

## Use

`unifi-gateway` 0.3.0 must be installed on the server. Copy the example config to `/etc/lte-mw/lte-mw.conf` and enter the Cisco password. Leave `inform_url` empty, or set it to the inform port of the server. Leave `remote` empty if the config proxy should read the gateway address from the route on the router.

```text
sudo install -m 755 lte-mw/lte-mw.py /usr/local/bin/lte-mw
sudo install -m 644 lte-mw/lte-mw.service /etc/systemd/system/lte-mw.service
sudo systemctl daemon-reload
sudo systemctl start lte-mw
sudo journalctl -u lte-mw -f
```

Adopt the **U5G Backup** device on the server. `sudo lte-mw status` shows the reported endpoint, the tunnel address assigned by the server, and whether that address has been applied on the router.

On the Cisco this creates `Tunnel1` with the address assigned by the server, NAT inside, and one entry each in access lists 110 and 120 for that network. A leftover lab route via `10.255.255.1` is removed if it is present.

## Example setup

The addresses below are an example. The Gateway Lite is already adopted on the UOS server. The config proxy reaches the UOS server and the Cisco. The Cisco SIM is inserted, the modem can register, and the APN of that SIM is already set. The proxy does not create the dialer, the NAT, or the SIM profile.

```text
Internet
   |
Gateway Lite WAN

UOS server          192.168.1.10
Gateway Lite LAN    192.168.1.1
Config proxy        192.168.1.20
Client LAN          192.168.1.0/24

Gateway Lite        192.168.3.10 ---- Cisco Gi0 192.168.3.1 ---- Cellular0 ---- Internet
```

The proxy default gateway is `192.168.1.1`, so it reaches the Cisco through the Gateway Lite. Inform reports `192.168.3.1`. The GRE runs between `192.168.3.10` and `192.168.3.1`.

Proxy config for this example:

```text
[adopt]
inform_url = http://192.168.1.10:8080/inform

[gre]
remote = 192.168.3.10

[cisco]
host = 192.168.3.1
port = 23
username = proxy
password =
```

On the UOS server, adopt the device **U5G Backup**. The server then creates the backup WAN and assigns the inner GRE addresses. No manual WAN and no manual GRE addresses are required.

### Minimal Cisco config

This is the config assumed before the proxy runs. `Tunnel1` is absent. Access lists 110 and 120 already exist, because the proxy only adds the GRE network to them. The client LAN may dial and is translated. The transfer network `192.168.3.0/24` is not interesting traffic, except DNS from the Gateway Lite. The idle timeout is 180 seconds. The Cisco does not advertise a default route to the Gateway Lite. The password is not part of this example.

```text
hostname lte-backup
!
username proxy privilege 15 secret <password>
!
chat-script lte "" "AT!CALL" TIMEOUT 60 "OK"
!
interface GigabitEthernet0
 ip address 192.168.3.1 255.255.255.0
 ip nat inside
!
interface Cellular0
 ip address negotiated
 ip nat outside
 ip mtu 1430
 encapsulation slip
 ip tcp adjust-mss 1390
 dialer in-band
 dialer idle-timeout 180 either
 dialer string lte
 dialer-group 1
!
ip nat inside source list 110 interface Cellular0 overload
!
access-list 110 permit ip 192.168.1.0 0.0.0.255 any
access-list 110 permit udp host 192.168.3.10 any eq 53
access-list 110 permit tcp host 192.168.3.10 any eq 53
access-list 120 permit ip 192.168.1.0 0.0.0.255 any
access-list 120 permit udp host 192.168.3.10 any eq 53
access-list 120 permit tcp host 192.168.3.10 any eq 53
dialer-list 1 protocol ip list 120
!
ip route 0.0.0.0 0.0.0.0 Cellular0
ip route 192.168.1.0 255.255.255.0 192.168.3.10
!
line vty 0 4
 login local
 transport input telnet ssh
```

After adoption, if the server assigns `100.127.125.128/31`, the proxy adds the tunnel and the matching ACL lines. The server chooses the actual addresses.

```text
interface Tunnel1
 description unifi-gre
 ip address 100.127.125.128 255.255.255.254
 ip mtu 1400
 ip nat inside
 tunnel source GigabitEthernet0
 tunnel destination 192.168.3.10
 tunnel mode gre ip
!
access-list 110 remark lte-mw 100.127.125.128/31
access-list 110 permit ip 100.127.125.128 0.0.0.1 any
access-list 120 remark lte-mw 100.127.125.128/31
access-list 120 permit ip 100.127.125.128 0.0.0.1 any
```
