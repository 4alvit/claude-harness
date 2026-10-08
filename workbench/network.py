"""Opt-in HTTPS listener on one owner-selected RFC1918 address."""
from __future__ import annotations

import ipaddress
import json
from pathlib import Path
import shutil
import ssl
import subprocess

from .config import private_dir, write_private

PRIVATE = tuple(ipaddress.ip_network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def validate_address(host, cidr, port):
    address = ipaddress.IPv4Address(host)
    subnet = ipaddress.IPv4Network(cidr)
    if not any(address in network and subnet.subnet_of(network) for network in PRIVATE):
        raise ValueError("LAN address and allowed subnet must be inside the same RFC1918 network")
    if address not in subnet or address in {subnet.network_address, subnet.broadcast_address}:
        raise ValueError("LAN host must be a usable address in the allowed subnet")
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("LAN port must be 1024..65535")
    return address, subnet


class LAN:
    def __init__(self, data):
        self.address, self.subnet = validate_address(data["host"], data["allow_subnet"], data["port"])
        self.host, self.port = str(self.address), data["port"]
        self.origin = f"https://{self.host}:{self.port}"
        self.cert, self.key = Path(data["cert"]), Path(data["key"])

    def ssl_context(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(self.cert, self.key)
        return context

    def accepts_peer(self, peer):
        try:
            return ipaddress.ip_address(peer) in self.subnet
        except ValueError:
            return False


def read_lan(state):
    path = state / "lan.json"
    if path.is_symlink():
        raise ValueError("LAN configuration must not be a symlink")
    if not path.exists():
        return None
    if path.stat().st_size > 8192:
        raise ValueError("Invalid LAN configuration")
    return LAN(json.loads(path.read_text()))


def setup_lan(state, host, cidr, port):
    """Generate a private local CA and leaf; do not change any OS trust store."""
    address, subnet = validate_address(host, cidr, port)
    state = private_dir(state)
    if (state / "lan.json").exists():
        raise ValueError("LAN is already configured; disable it before changing its address")
    openssl = shutil.which("openssl")
    if not openssl:
        raise ValueError("OpenSSL is required to prepare the LAN certificate")
    # Each address has a separate identity. Re-enabling the same address keeps
    # the trusted certificate; changing it requires a newly trusted certificate.
    tls = private_dir(state / ("tls-" + str(address)))
    ca, ca_key = tls / "workbench-ca.crt", tls / "workbench-ca.key"
    cert, key = tls / "server.crt", tls / "server.key"
    if not all(path.is_file() and not path.is_symlink() for path in (ca, ca_key, cert, key)):
        if any(tls.iterdir()):
            raise ValueError("Partial TLS setup exists; inspect its directory before retrying")
        config = tls / "openssl.cnf"
        write_private(config, f"""[req]
distinguished_name = subject
prompt = no
[subject]
CN = Harness Workbench {address}
[root]
basicConstraints = critical,CA:TRUE,pathlen:0
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid:always
nameConstraints = critical,permitted;IP:{address}/255.255.255.255
[server]
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid:always
subjectAltName = IP:{address}
""")
        def run(*args):
            subprocess.run([openssl, *map(str, args)], check=True, capture_output=True, timeout=30)
        run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650", "-config", config,
            "-extensions", "root", "-keyout", ca_key, "-out", ca)
        run("req", "-new", "-newkey", "rsa:2048", "-nodes", "-config", config,
            "-keyout", key, "-out", tls / "server.csr")
        run("x509", "-req", "-in", tls / "server.csr", "-CA", ca, "-CAkey", ca_key,
            "-CAcreateserial", "-days", "365", "-extfile", config, "-extensions", "server", "-out", cert)
        for path in tls.iterdir():
            path.chmod(0o600)
    data = {"host": str(address), "allow_subnet": str(subnet), "port": port,
            "cert": str(cert), "key": str(key)}
    LAN(data).ssl_context()
    write_private(state / "lan.json", json.dumps(data, indent=2) + "\n")
    return ca, f"https://{address}:{port}"
