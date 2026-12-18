#!/usr/bin/env python3
"""UniFi LTE middleware.

Informs a UOS / Network server as a 5G backup and reports the Cisco LAN
address as the device endpoint. The server then builds its GRE toward that
address. This program reads the inner address the server assigns and
configures that GRE on the Cisco. An empty inform URL uses discovery.
"""

import configparser
import ipaddress
import json
import logging
import os
import re
import signal
import socket
import subprocess
import sys
import time

CONFIG_PATH = os.environ.get("LTE_MW_CONFIG", "/etc/lte-mw/lte-mw.conf")
GW_CONF = "/etc/unifi-gateway/unifi-gateway.conf"
GW_LOG = "/etc/unifi-gateway/unhandled_commands.json"
STATE_PATH = "/var/lib/lte-mw/applied.json"
LAB_ACL = "100.127.125.128 0.0.0.1"
LAB_ROUTE = "100.127.125.128 255.255.255.254 10.255.255.1"
VIA_RE = re.compile(r"\bvia (\d+\.\d+\.\d+\.\d+)")
INFORM_RE = re.compile(rb"https?://[^\s\x00\"']+/inform")

logging.basicConfig(level=logging.INFO, format="%(asctime)s [lte-mw] %(message)s")
LOG = logging.getLogger("lte-mw")
STOP = False
CHILD = None
FOUND = {"url": "", "how": ""}


def _stop(signum, _frame):
    global STOP
    STOP = True
    LOG.info("Signal %s, Dienst endet", signum)
    if CHILD is not None and CHILD.poll() is None:
        CHILD.terminate()


def load_config(path):
    parser = configparser.RawConfigParser()
    read = parser.read(path)
    if not read:
        raise SystemExit("Config fehlt: %s" % path)
    for section in ("adopt", "gre", "cisco"):
        if not parser.has_section(section):
            parser.add_section(section)
    return parser


def cfg_get(parser, section, key):
    if not parser.has_option(section, key):
        return ""
    return parser.get(section, key).strip()


def lan_identity(mac_override):
    raw = subprocess.check_output(["ip", "-j", "addr", "show", "dev", "eth0"], text=True)
    info = json.loads(raw)[0]
    mac = (mac_override or info.get("address") or "").lower()
    address = ""
    for item in info.get("addr_info") or []:
        if item.get("family") == "inet":
            address = item["local"]
            break
    if not address or not mac:
        raise RuntimeError("eth0 hat keine IPv4-Adresse oder keine MAC")
    return address, mac


def default_gateway():
    with open("/proc/net/route", encoding="ascii") as handle:
        for line in handle.read().splitlines()[1:]:
            fields = line.split()
            if len(fields) < 4 or fields[1] != "00000000":
                continue
            if not int(fields[3], 16) & 2:
                continue
            return socket.inet_ntoa(int(fields[2], 16).to_bytes(4, "little"))
    return ""


def adopted():
    if not os.path.exists(GW_CONF):
        return False
    parser = configparser.RawConfigParser()
    parser.read(GW_CONF)
    return parser.has_option("gateway", "is_adopted") and parser.getboolean("gateway", "is_adopted")


def ensure_endpoint():
    """Interface without an IPv4 address, so the inform falls back to lan_ip."""
    subprocess.run(["ip", "link", "add", "endpoint", "type", "dummy"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["ip", "addr", "flush", "dev", "endpoint"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["ip", "link", "set", "endpoint", "up"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def write_gateway_config(mac, broadcast, cisco_ip):
    ports = [
        {"ifname": "eth0", "name": "eth0", "type": "lan", "realif": "endpoint", "mac": mac},
        {"ifname": "eth1", "name": "eth1", "type": "wan", "realif": "endpoint", "mac": mac},
    ]
    # Merged last into the adopted inform, so the live VM address cannot win.
    extra = json.dumps({
        "ip": cisco_ip,
        "connect_request_ip": cisco_ip,
        "netmask": "255.255.255.0",
    })
    text = "\n".join(
        [
            "[global]",
            "pid_file = /run/unifi-gateway.pid",
            "disable_broadcast = %s" % ("False" if broadcast else "True"),
            "",
            "[gateway]",
            "is_adopted = False",
            "device = UMBBE633",
            "device_display = U5G Backup",
            "firmware = 1.5.1",
            "hostname = lte-mw",
            "use_aes_gcm = False",
            "lan_ip = %s" % cisco_ip,
            "lan_mac = %s" % mac,
            "ping_target = %s" % (default_gateway() or cisco_ip),
            "ports = %s" % json.dumps(ports),
            "extra_inform = %s" % extra,
            "",
            "[provisioned]",
            "",
        ]
    )
    os.makedirs(os.path.dirname(GW_CONF), exist_ok=True)
    fd = os.open(GW_CONF, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)


def gateway_env():
    env = os.environ.copy()
    env["UNIFI_GW_CONFIG"] = GW_CONF
    env["UNIFI_GW_LOG_LEVEL"] = "INFO"
    return env


def stop_child():
    global CHILD
    if CHILD is not None and CHILD.poll() is None:
        CHILD.terminate()
        try:
            CHILD.wait(timeout=8)
        except subprocess.TimeoutExpired:
            CHILD.kill()
            CHILD.wait(timeout=5)
    CHILD = None
    try:
        os.remove("/run/unifi-gateway.pid")
    except OSError:
        pass


def start_gateway(args):
    global CHILD
    stop_child()
    CHILD = subprocess.Popen(args, env=gateway_env())
    return CHILD


def discover_inform_url(local_ip):
    try:
        socket.getaddrinfo("unifi", 8080, type=socket.SOCK_STREAM)
        return "http://unifi:8080/inform", "Name unifi"
    except socket.gaierror:
        pass
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", 10001))
        group = socket.inet_aton("233.89.188.1") + socket.inet_aton("0.0.0.0")
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, group)
        sock.settimeout(8)
        deadline = time.time() + 8
        while time.time() < deadline and not STOP:
            try:
                payload, sender = sock.recvfrom(4096)
            except socket.timeout:
                break
            if sender[0] == local_ip:
                continue
            match = INFORM_RE.search(payload)
            if match:
                return match.group(0).decode("ascii", "ignore"), "Discovery von %s" % sender[0]
    except OSError as exc:
        LOG.warning("Discovery nicht moeglich: %s", exc)
    finally:
        sock.close()
    return "", ""


def read_tunnel():
    if not os.path.exists(GW_LOG):
        return None
    try:
        with open(GW_LOG, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return None
    entry = data.get("setparam/system_cfg") or {}
    value = (entry.get("payload") or {}).get("value") or ""
    if not isinstance(value, str):
        value = json.dumps(value)
    fields = {}
    for line in value.splitlines():
        if not line.startswith("mbb.gre.") or "=" not in line:
            continue
        key, raw = line.split("=", 1)
        fields[key.strip()] = raw.strip()
    address = fields.get("mbb.gre.tunnel.ip", "")
    netmask = fields.get("mbb.gre.tunnel.netmask", "")
    if not address or not netmask:
        return None
    try:
        network = ipaddress.ip_network("%s/%s" % (address, netmask), strict=False)
    except ValueError:
        return None
    return {
        "address": address,
        "netmask": netmask,
        "prefix": network.prefixlen,
        "network": str(network.network_address),
        "wildcard": str(network.hostmask),
        "label": "%s/%s" % (network.network_address, network.prefixlen),
    }


def load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    fd = os.open(STATE_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=2, sort_keys=True)
        handle.write("\n")


def choose_remote(parser, session):
    """UXG address on the Cisco LAN. That is the other GRE endpoint."""
    configured = cfg_get(parser, "gre", "remote")
    if configured:
        return configured, "Config"
    hint = default_gateway() or "10.10.0.1"
    text = session._command("show ip route %s" % hint, check_prompt=True)
    match = VIA_RE.search(text)
    if not match:
        raise RuntimeError("keine UXG-Adresse im Cisco-LAN gefunden")
    return match.group(1), "Route auf dem Router"


class CiscoSession:
    def __init__(self, host, port, username, password, timeout=15):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.timeout = timeout
        self.sock = None

    def __enter__(self):
        self.sock = socket.create_connection((self.host, self.port), self.timeout)
        banner = _read_until(self.sock, ("Username:", "User Name:", "login:"), self.timeout)
        if "Username:" not in banner and "User Name:" not in banner and "login:" not in banner:
            raise RuntimeError("der Router hat keine Login-Aufforderung geschickt")
        self.sock.sendall((self.username + "\r\n").encode())
        asked = _read_until(self.sock, ("Password:", "password:"), self.timeout)
        if "assword:" not in asked:
            raise RuntimeError("der Router hat kein Passwort verlangt")
        self.sock.sendall((self.password + "\r\n").encode())
        landed = _read_until(self.sock, ("#", ">", "% Login invalid", "% Bad"), self.timeout)
        if "invalid" in landed.lower() or "bad passwords" in landed.lower() or not _prompt(landed):
            raise RuntimeError("Anmeldung am Router abgelehnt")
        self._command("terminal length 0", check_prompt=True)
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            self.sock.sendall(b"exit\r\n")
        except OSError:
            pass
        self.sock.close()

    def _command(self, command, check_prompt):
        self.sock.sendall((command + "\r\n").encode())
        text = _read_until(self.sock, ("#", ">", "--More--"), self.timeout)
        while "--More--" in text:
            self.sock.sendall(b" ")
            text += _read_until(self.sock, ("#", ">", "--More--"), self.timeout)
        if check_prompt and not _prompt(text):
            raise RuntimeError("keine Antwort auf: %s" % command.split()[0])
        secret = self.password
        lines = []
        for line in text.replace("\r", "").split("\n"):
            if secret and secret in line:
                continue
            if line.strip() == command.strip():
                continue
            lines.append(line)
        return "\n".join(lines).strip()

    def apply(self, lines):
        entered = self._command("configure terminal", check_prompt=True)
        if "(config" not in entered:
            raise RuntimeError("Konfigurationsmodus nicht erreicht")
        for line in lines:
            result = self._command(line, check_prompt=True)
            lowered = result.lower()
            if line.startswith("no "):
                continue
            if "% invalid" in lowered or "% incomplete" in lowered or "% ambiguous" in lowered:
                self._command("end", check_prompt=False)
                raise RuntimeError("Router hat abgelehnt: %s" % line)
        self._command("end", check_prompt=True)
        saved = self._command("write memory", check_prompt=True)
        if "ok" not in saved.lower():
            raise RuntimeError("write memory ohne Bestaetigung")


def _negotiate(buf, sock):
    out = bytearray()
    index = 0
    while index < len(buf):
        if buf[index] != 255 or index + 1 >= len(buf):
            out.append(buf[index])
            index += 1
            continue
        cmd = buf[index + 1]
        if cmd == 255:
            out.append(255)
            index += 2
            continue
        if cmd in (251, 252, 253, 254) and index + 2 < len(buf):
            opt = buf[index + 2]
            reply = 254 if cmd in (251, 252) else 252
            sock.sendall(bytes((255, reply, opt)))
            index += 3
            continue
        if cmd == 250:
            end = buf.find(bytes((255, 240)), index + 2)
            index = len(buf) if end < 0 else end + 2
            continue
        index += 2
    return bytes(out)


def _read_until(sock, markers, timeout):
    sock.settimeout(timeout)
    data = b""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            chunk = sock.recv(4096)
        except socket.timeout:
            break
        if not chunk:
            break
        data += _negotiate(chunk, sock)
        text = data.decode("latin1", "replace")
        if any(marker in text for marker in markers):
            return text
    return data.decode("latin1", "replace")


def _prompt(text):
    stripped = text.replace("\r", "").rstrip()
    return stripped.endswith("#") or stripped.endswith(">")


def cisco_lines(tunnel, destination, state):
    acl = "%s %s" % (tunnel["network"], tunnel["wildcard"])
    lines = [
        "interface Tunnel1",
        "description unifi-gre",
        "ip address %s %s" % (tunnel["address"], tunnel["netmask"]),
        "ip mtu 1400",
        "ip nat inside",
        "tunnel source GigabitEthernet0",
        "tunnel destination %s" % destination,
        "tunnel mode gre ip",
        "exit",
        "no ip route %s" % LAB_ROUTE,
    ]
    previous_acl = state.get("acl", "")
    if previous_acl and previous_acl != acl:
        lines.append("no access-list 110 permit ip %s any" % previous_acl)
        lines.append("no access-list 120 permit ip %s any" % previous_acl)
    if acl != LAB_ACL:
        lines.append("no access-list 110 permit ip %s any" % LAB_ACL)
        lines.append("no access-list 120 permit ip %s any" % LAB_ACL)
    lines.extend(
        [
            "access-list 110 remark lte-mw %s" % tunnel["label"],
            "access-list 110 permit ip %s any" % acl,
            "access-list 120 remark lte-mw %s" % tunnel["label"],
            "access-list 120 permit ip %s any" % acl,
        ]
    )
    return lines, acl


def apply_controller_config(parser):
    tunnel = read_tunnel()
    if tunnel is None:
        return
    password = cfg_get(parser, "cisco", "password")
    if not password:
        LOG.warning("Der Server hat %s vergeben. Das Cisco-Passwort fehlt noch", tunnel["label"])
        return
    host = cfg_get(parser, "cisco", "host")
    port = int(cfg_get(parser, "cisco", "port") or "23")
    with CiscoSession(host, port, cfg_get(parser, "cisco", "username"), password) as session:
        remote, source = choose_remote(parser, session)
        state = load_state()
        fingerprint = {
            "address": tunnel["address"],
            "netmask": tunnel["netmask"],
            "remote": remote,
            "endpoint": host,
        }
        if all(state.get(key) == value for key, value in fingerprint.items()):
            return
        lines, acl = cisco_lines(tunnel, remote, state)
        LOG.info(
            "Server hat %s vergeben. GRE %s nach %s (%s)",
            tunnel["label"], host, remote, source,
        )
        for line in lines:
            LOG.info("Router: %s", line)
        session.apply(lines)
    fingerprint["acl"] = acl
    save_state(fingerprint)
    LOG.info("Router gespeichert. Idle-Timeout 180 bleibt unveraendert")


def inform_target(parser, vm_ip):
    configured = cfg_get(parser, "adopt", "inform_url")
    if configured:
        return configured, "Config"
    if FOUND["url"]:
        return FOUND["url"], FOUND["how"]
    found, how = discover_inform_url(vm_ip)
    if found:
        FOUND["url"] = found
        FOUND["how"] = how
        return found, how
    return "", ""


def run():
    global CHILD
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    os.makedirs("/var/lib/lte-mw", exist_ok=True)
    os.makedirs("/run", exist_ok=True)
    ensure_endpoint()
    mode = ""
    told_adopt = False
    while not STOP:
        parser = load_config(CONFIG_PATH)
        try:
            vm_ip, mac = lan_identity("")
        except (subprocess.CalledProcessError, RuntimeError, IndexError) as exc:
            LOG.warning("Netz noch nicht bereit: %s", exc)
            time.sleep(3)
            continue
        if adopted():
            if CHILD is None or CHILD.poll() is not None:
                LOG.info("Bereits adoptiert, Inform laeuft")
                start_gateway(["/usr/bin/unifi-gateway", "run"])
                mode = "inform"
            try:
                apply_controller_config(parser)
            except (RuntimeError, subprocess.CalledProcessError, OSError) as exc:
                LOG.warning("Uebernahme noch nicht moeglich: %s", exc)
            time.sleep(5)
            continue
        url, how = inform_target(parser, vm_ip)
        cisco_ip = cfg_get(parser, "cisco", "host")
        if not cisco_ip:
            LOG.warning("cisco host fehlt in der Config")
            time.sleep(5)
            continue
        if not url:
            if mode != "discover":
                write_gateway_config(mac, broadcast=True, cisco_ip=cisco_ip)
                LOG.info("Keine Inform-URL. Standard-Adopt, Endpunkt %s", cisco_ip)
                start_gateway(["/usr/bin/unifi-gateway", "run"])
                mode = "discover"
            time.sleep(5)
            continue
        if mode != "adopt" or (CHILD is not None and CHILD.poll() is None and mode == "discover"):
            write_gateway_config(mac, broadcast=False, cisco_ip=cisco_ip)
            stop_child()
            LOG.info("Inform an %s (%s), Endpunkt %s. Im UOS das Geraet U5G Backup adoptieren", url, how, cisco_ip)
            mode = "adopt"
            told_adopt = False
        result = subprocess.run(
            ["/usr/bin/unifi-gateway", "set-adopt", "-s", url],
            env=gateway_env(),
            text=True,
            capture_output=True,
            timeout=40,
        )
        combined = (result.stdout or "") + (result.stderr or "")
        if "adopt from GUI" in combined and not told_adopt:
            LOG.info("Der Server hat das Geraet. Jetzt im UOS adoptieren")
            told_adopt = True
        elif result.returncode != 0:
            LOG.warning("set-adopt endete mit %s", result.returncode)
        if adopted():
            LOG.info("Adoption abgeschlossen, Inform laeuft")
            start_gateway(["/usr/bin/unifi-gateway", "run"])
            mode = "inform"
            continue
        time.sleep(10)
    stop_child()


def status():
    parser = load_config(CONFIG_PATH)
    print("inform_url = %s" % (cfg_get(parser, "adopt", "inform_url") or "(Standard-Adopt)"))
    print("endpunkt = %s" % (cfg_get(parser, "cisco", "host") or "(fehlt)"))
    print("gre.remote = %s" % (cfg_get(parser, "gre", "remote") or "(UXG-Adresse aus der Router-Route)"))
    print("adoptiert = %s" % adopted())
    tunnel = read_tunnel()
    if tunnel:
        print("server = %s/%s" % (tunnel["address"], tunnel["prefix"]))
    else:
        print("server = noch keine Tunneladresse")
    state = load_state()
    if state:
        print("angewendet = %s/%s von %s nach %s" % (
            state.get("address", ""), state.get("netmask", ""), state.get("endpoint", ""), state.get("remote", ""),
        ))
    else:
        print("angewendet = noch nicht")


def main(argv):
    if len(argv) != 2 or argv[1] not in ("run", "status"):
        raise SystemExit("Aufruf: lte-mw run | status")
    if argv[1] == "status":
        status()
        return
    run()


if __name__ == "__main__":
    main(sys.argv)
