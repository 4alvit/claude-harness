"""Opt-in HTTPS listener on one owner-selected RFC1918 address."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import secrets
import shutil
import ssl
import stat
import subprocess
import tempfile
import time

from .config import private_dir, write_private

# This table *is* RFC1918: validate_address() accepts a LAN listener only when the address and its
# subnet sit inside one of these three networks. They are the standard's definition, not an address
# anyone dials, so there is nothing here to make configurable.
PRIVATE = tuple(ipaddress.ip_network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))  # NOSONAR
TLS_LIMIT = 64 * 1024


class _InvalidCertificate(ValueError):
    """The readable TLS material failed cryptographic validation."""


def validate_address(host, cidr, port):
    if not isinstance(host, str) or not isinstance(cidr, str):
        raise ValueError("LAN host and allowed subnet must be IPv4 strings")
    address = ipaddress.IPv4Address(host)
    subnet = ipaddress.IPv4Network(cidr)
    if not any(address in network and subnet.subnet_of(network) for network in PRIVATE):
        raise ValueError("LAN address and allowed subnet must be inside the same RFC1918 network")
    if address not in subnet or address in {subnet.network_address, subnet.broadcast_address}:
        raise ValueError("LAN host must be a usable address in the allowed subnet")
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("LAN port must be 1024..65535")
    return address, subnet


def _check_directory(path, label):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077):
        raise ValueError(f"{label} must be an owner-only directory, not a symlink")


def _check_file(info, label):
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or info.st_nlink != 1):
        raise ValueError(f"{label} must be an owner-only regular file without links")


def _read_private(path, label, limit=TLS_LIMIT):
    """Bound the actual read and check the opened inode before reading anything."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        raise
    except OSError:
        raise ValueError(f"{label} must be a readable owner-only regular file without links") from None
    try:
        info = os.fstat(fd)
        _check_file(info, label)
        if info.st_size > limit:
            raise ValueError(f"{label} exceeds its size limit")
        data = bytearray()
        while len(data) <= limit:
            part = os.read(fd, min(8192, limit + 1 - len(data)))
            if not part:
                return bytes(data)
            data.extend(part)
        raise ValueError(f"{label} exceeds its size limit")
    finally:
        os.close(fd)


def _fingerprint(pem):
    text = pem.decode("ascii").strip()
    if text.count("-----BEGIN CERTIFICATE-----") != 1 or text.count("-----END CERTIFICATE-----") != 1:
        raise ValueError("LAN certificate must contain exactly one PEM certificate")
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(text)).hexdigest().upper()


def _tls_context(cert, key, ca, host):
    """Validate chain, dates, address and key through a TLS handshake without sockets."""
    try:
        _fingerprint(ca)
        with tempfile.TemporaryDirectory(prefix="workbench-tls-check-") as temporary:
            root = Path(temporary)
            write_private(root / "server.crt", cert.decode("ascii"))
            write_private(root / "server.key", key.decode("ascii"))
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(root / "server.crt", root / "server.key", password=lambda: "")
        trust = ssl.create_default_context(cadata=ca.decode("ascii"))
        trust.hostname_checks_common_name = False
        incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
        client_in, client_out = ssl.MemoryBIO(), ssl.MemoryBIO()
        server = context.wrap_bio(incoming, outgoing, server_side=True)
        client = trust.wrap_bio(client_in, client_out, server_hostname=host)
        server_done = client_done = False
        for _ in range(16):
            if not client_done:
                try:
                    client.do_handshake()
                    client_done = True
                except ssl.SSLWantReadError:
                    pass
            if client_out.pending:
                incoming.write(client_out.read())
            if not server_done:
                try:
                    server.do_handshake()
                    server_done = True
                except ssl.SSLWantReadError:
                    pass
            if outgoing.pending:
                client_in.write(outgoing.read())
            if server_done and client_done:
                fingerprint = hashlib.sha256(client.getpeercert(binary_form=True)).hexdigest().upper()
                return context, client.getpeercert(), fingerprint
        raise ValueError("LAN certificate validation did not complete")
    except (ssl.SSLError, UnicodeError, ValueError):
        raise _InvalidCertificate("LAN certificate, private key or CA is invalid, expired, or does not match the LAN address; renew the certificate or restore its CA") from None


class LAN:
    def __init__(self, data, state=None):
        if not isinstance(data, dict) or set(data) != {"host", "allow_subnet", "port", "cert", "key"}:
            raise ValueError("Invalid LAN configuration; expected host, allow_subnet, port, cert and key")
        try:
            self.address, self.subnet = validate_address(data["host"], data["allow_subnet"], data["port"])
        except ValueError:
            raise ValueError("Invalid LAN address, allowed subnet or port; configure an explicit RFC1918 address and subnet") from None
        if not all(isinstance(data[name], str) and data[name] and "\0" not in data[name] for name in ("cert", "key")):
            raise ValueError("Invalid LAN certificate paths")
        self.host, self.port = str(self.address), data["port"]
        self.origin = f"https://{self.host}:{self.port}"
        self.cert, self.key = Path(data["cert"]), Path(data["key"])
        self.tls = (Path(state) / ("tls-" + self.host)) if state is not None else self.cert.parent
        self.ca = self.tls / "workbench-ca.crt"
        if state is not None:
            parent = self.cert.parent
            if (not self.cert.is_absolute() or self.cert.name != "server.crt"
                    or self.key != parent / "server.key"
                    or (parent != self.tls and (parent.parent != self.tls or not parent.name.startswith("leaf-")))
                    or ".." in self.cert.parts):
                raise ValueError("LAN certificate paths must stay inside their managed TLS directory")

    def _checked_context(self):
        _check_directory(self.tls, "LAN TLS directory")
        if self.cert.parent != self.tls:
            _check_directory(self.cert.parent, "LAN certificate directory")
        cert = _read_private(self.cert, "LAN certificate")
        key = _read_private(self.key, "LAN private key")
        ca = _read_private(self.ca, "LAN CA certificate")
        return _tls_context(cert, key, ca, self.host)

    def ssl_context(self):
        return self._checked_context()[0]

    def accepts_peer(self, peer):
        try:
            return ipaddress.ip_address(peer) in self.subnet
        except ValueError:
            return False


def read_lan(state):
    state = Path(state).expanduser().absolute()
    try:
        _check_directory(state, "Workbench state directory")
        state = state.resolve()
        raw = _read_private(state / "lan.json", "LAN configuration", 8192)
    except FileNotFoundError:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError("Invalid LAN configuration JSON; restore it or disable LAN access") from None
    return LAN(data, state)


def _certificate_summary(before, after, fingerprint):
    before, after = ssl.cert_time_to_seconds(before), ssl.cert_time_to_seconds(after)
    return {"not_before": datetime.fromtimestamp(before, timezone.utc).isoformat(),
            "not_after": datetime.fromtimestamp(after, timezone.utc).isoformat(),
            "expires_in_days": round((after - time.time()) / 86400, 1),
            "sha256_fingerprint": fingerprint}


def lan_status(state):
    """Read-only configuration/TLS diagnostics; never enables access or installs trust."""
    result = {"enabled": False, "healthy": True, "origin": None, "host": None, "port": None,
              "allow_subnet": None, "ca_certificate": None, "ca_sha256_fingerprint": None,
              "certificate": None, "errors": [], "warnings": []}
    try:
        result["enabled"] = os.path.lexists(Path(state).expanduser() / "lan.json")
        lan = read_lan(state)
        if lan is None:
            result["enabled"] = False
            return result
        result.update(enabled=True, origin=lan.origin, host=lan.host, port=lan.port,
                      allow_subnet=str(lan.subnet), ca_certificate=str(lan.ca))
        try:
            _, certificate, fingerprint = lan._checked_context()
        except _InvalidCertificate:
            # Expired/untrusted certificates still have useful diagnostic dates.
            # OpenSSL is optional for this fallback; do not hide the original error.
            try:
                cert = _read_private(lan.cert, "LAN certificate")
                dates = dict(line.split("=", 1) for line in
                             _openssl("x509", "-noout", "-startdate", "-enddate", input=cert).decode("ascii").splitlines())
                result["certificate"] = _certificate_summary(dates["notBefore"], dates["notAfter"], _fingerprint(cert))
                result["ca_sha256_fingerprint"] = _fingerprint(_read_private(lan.ca, "LAN CA certificate"))
            except (OSError, ValueError, KeyError):
                pass
            raise
        result["certificate"] = _certificate_summary(certificate["notBefore"], certificate["notAfter"], fingerprint)
        result["ca_sha256_fingerprint"] = _fingerprint(_read_private(lan.ca, "LAN CA certificate"))
        if result["certificate"]["expires_in_days"] < 30:
            result["warnings"].append("LAN certificate expires within 30 days; run lan-renew and restart Workbench")
        try:
            _read_private(lan.tls / "workbench-ca.key", "LAN CA private key")
        except FileNotFoundError:
            result["warnings"].append("LAN CA private key is missing; restore it before certificate renewal")
    except FileNotFoundError:
        result["errors"].append("LAN certificate or key is missing; run lan-renew to recover it, or restore the original CA files")
    except ValueError as error:
        result["errors"].append(str(error))
    except OSError:
        result["errors"].append("Cannot read LAN configuration or certificates; check ownership and owner-only permissions")
    result["healthy"] = not result["errors"]
    return result


@contextmanager
def _configuration_lock(state):
    try:
        fd = os.open(state / ".lan.lock", os.O_RDWR | os.O_CREAT | os.O_NONBLOCK | os.O_NOFOLLOW, 0o600)
    except OSError:
        raise ValueError("LAN configuration lock must be an owner-only regular file without links") from None
    try:
        _check_file(os.fstat(fd), "LAN configuration lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another LAN configuration operation is in progress; retry when it finishes") from None
        yield
    finally:
        os.close(fd)


def _openssl(*args, input=None):
    executable = shutil.which("openssl")
    if not executable:
        raise ValueError("OpenSSL is required to prepare the LAN certificate")
    try:
        return subprocess.run([executable, *map(str, args)], input=input,
                              check=True, capture_output=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        raise ValueError("OpenSSL could not prepare the LAN certificate; existing CA and configuration were preserved") from None


def _certificate_config(address):
    return f"""[req]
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
"""


def _generate_leaf(stage, address):
    config = stage / "openssl.cnf"
    write_private(config, _certificate_config(address))
    _openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-config", config,
             "-keyout", stage / "server.key", "-out", stage / "server.csr")
    _openssl("x509", "-req", "-in", stage / "server.csr", "-CA", stage / "workbench-ca.crt",
             "-CAkey", stage / "workbench-ca.key", "-set_serial", "0x" + secrets.token_hex(19),
             "-days", "365", "-extfile", config, "-extensions", "server", "-out", stage / "server.crt")
    for path in stage.iterdir():
        path.chmod(0o600)
    _tls_context(_read_private(stage / "server.crt", "LAN certificate"),
                 _read_private(stage / "server.key", "LAN private key"),
                 _read_private(stage / "workbench-ca.crt", "LAN CA certificate"), str(address))
    config.unlink()
    (stage / "server.csr").unlink()


def _prepare_tls(state, address, *, renew=False):
    tls = state / ("tls-" + str(address))
    existing = os.path.lexists(tls)
    if existing:
        _check_directory(tls, "LAN TLS directory")
    with tempfile.TemporaryDirectory(prefix=".lan-prepare-", dir=state) as temporary:
        stage = Path(temporary) / "tls"
        stage.mkdir(mode=0o700)
        if existing and any(tls.iterdir()):
            # Preserve the CA identity even after an interrupted older setup.
            try:
                ca = _read_private(tls / "workbench-ca.crt", "LAN CA certificate")
                ca_key = _read_private(tls / "workbench-ca.key", "LAN CA private key")
            except FileNotFoundError:
                raise ValueError("Partial LAN CA setup; restore the original CA certificate and key before retrying") from None
            if _openssl("x509", "-pubkey", "-noout", input=ca) != _openssl("pkey", "-pubout", "-passin", "pass:", input=ca_key):
                raise ValueError("LAN CA certificate and private key do not match; restore the original CA pair")
            if not renew:
                active = tls
                try:
                    name = _read_private(tls / "active-leaf", "LAN active certificate record", 128).decode("ascii").strip()
                except FileNotFoundError:
                    pass
                else:
                    if name != "." and (not name.startswith("leaf-") or "/" in name or "\\" in name):
                        raise ValueError("Invalid LAN active certificate record; restore it or renew the certificate")
                    active = tls / name
                    if os.path.lexists(active):
                        _check_directory(active, "LAN certificate directory")
                try:
                    cert = _read_private(active / "server.crt", "LAN certificate")
                    key = _read_private(active / "server.key", "LAN private key")
                except FileNotFoundError:
                    pass
                else:
                    try:
                        _tls_context(cert, key, ca, str(address))
                    except _InvalidCertificate:
                        # An explicit re-enable can refresh an expired/damaged
                        # leaf without changing the already trusted CA identity.
                        pass
                    else:
                        return active / "server.crt", active / "server.key"
            write_private(stage / "workbench-ca.crt", ca.decode("ascii"))
            write_private(stage / "workbench-ca.key", ca_key.decode("ascii"))
            _generate_leaf(stage, address)
            (stage / "workbench-ca.crt").unlink()
            (stage / "workbench-ca.key").unlink()
            leaf = tls / ("leaf-" + secrets.token_hex(12))
            os.replace(stage, leaf)
            return leaf / "server.crt", leaf / "server.key"
        if renew:
            raise ValueError("LAN CA files are missing; restore the original CA before renewing")
        config = stage / "openssl.cnf"
        write_private(config, _certificate_config(address))
        _openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650", "-config", config,
                 "-extensions", "root", "-keyout", stage / "workbench-ca.key", "-out", stage / "workbench-ca.crt")
        _generate_leaf(stage, address)
        os.replace(stage, tls)
        return tls / "server.crt", tls / "server.key"


def _save_lan(state, host, subnet, port, cert, key):
    data = {"host": str(host), "allow_subnet": str(subnet), "port": port,
            "cert": str(cert), "key": str(key)}
    tls = state / ("tls-" + str(host))
    write_private(tls / "active-leaf", ("." if cert.parent == tls else cert.parent.name) + "\n")
    write_private(state / "lan.json", json.dumps(data, indent=2) + "\n")
    return state / ("tls-" + str(host)) / "workbench-ca.crt", f"https://{host}:{port}"


def setup_lan(state, host, cidr, port):
    """Explicitly enable LAN access; repeated matching setup retains the CA and leaf."""
    address, subnet = validate_address(host, cidr, port)
    state = private_dir(state)
    with _configuration_lock(state):
        existing = read_lan(state)
        if existing:
            if (existing.address, existing.subnet, existing.port) != (address, subnet, port):
                raise ValueError("LAN is already configured; disable it before changing its address or subnet")
            existing.ssl_context()
            return existing.ca, existing.origin
        cert, key = _prepare_tls(state, address)
        return _save_lan(state, address, subnet, port, cert, key)


def renew_lan(state):
    """Explicitly replace the enabled LAN leaf certificate while retaining its CA."""
    state = Path(state).expanduser().absolute()
    _check_directory(state, "Workbench state directory")
    state = state.resolve()
    with _configuration_lock(state):
        lan = read_lan(state)
        if lan is None:
            raise ValueError("LAN access is not configured; run lan-setup first")
        cert, key = _prepare_tls(state, lan.address, renew=True)
        return _save_lan(state, lan.address, lan.subnet, lan.port, cert, key)


def disable_lan(state):
    """Remove only the enabled configuration, serializing against setup and renewal."""
    state = Path(state).expanduser().absolute()
    if not os.path.lexists(state):
        return
    _check_directory(state, "Workbench state directory")
    state = state.resolve()
    with _configuration_lock(state):
        (state / "lan.json").unlink(missing_ok=True)
