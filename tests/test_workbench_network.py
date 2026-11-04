"""LAN policy and real TLS transport fixtures; no external connections."""
import json
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from aiohttp import CookieJar, ClientConnectorCertificateError
from aiohttp.test_utils import TestClient, TestServer

from workbench import network
from workbench.config import write_private
from workbench.network import LAN, disable_lan, lan_status, read_lan, renew_lan, setup_lan, validate_address
from workbench.server import Workbench
from test_workbench_server import FakeJobs, FakeTerminals


class NetworkPolicyTests(unittest.TestCase):
    def test_requires_private_explicit_host_and_subnet(self):
        for host, subnet in [("0.0.0.0", "0.0.0.0/0"), ("8.8.8.8", "8.8.8.0/24"),
                              ("127.0.0.1", "127.0.0.0/8"), ("192.168.1.4", "192.168.2.0/24"),
                              ("192.168.1.0", "192.168.1.0/24"), ("192.168.1.255", "192.168.1.0/24")]:
            with self.subTest(host=host), self.assertRaises(ValueError):
                validate_address(host, subnet, 18788)
        validate_address("192.168.1.4", "192.168.1.0/24", 18788)

    def test_peer_subnet_is_enforced(self):
        policy = LAN({"host": "192.168.1.4", "allow_subnet": "192.168.1.0/24", "port": 18788,
                      "cert": "/unused", "key": "/unused"})
        self.assertTrue(policy.accepts_peer("192.168.1.8"))
        for peer in ["192.168.2.8", "8.8.8.8", "127.0.0.1", "::1", "bad"]:
            self.assertFalse(policy.accepts_peer(peer))


class LANFileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name).resolve() / "state"
        self.state.mkdir(mode=0o700)
        self.config = self.state / "lan.json"

    def test_disabled_status_does_not_create_state(self):
        missing = self.state / "missing"
        self.assertIsNone(read_lan(missing))
        self.assertEqual(lan_status(missing)["enabled"], False)
        disable_lan(missing)
        self.assertFalse(missing.exists())
        self.assertEqual(list(self.state.iterdir()), [])

    def test_fifo_configuration_is_rejected_without_blocking(self):
        os.mkfifo(self.config, mode=0o600)
        script = "from workbench.network import lan_status; import sys; s=lan_status(sys.argv[1]); assert s['enabled'] and not s['healthy']"
        result = subprocess.run([sys.executable, "-c", script, str(self.state)],
                                timeout=5, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_symlinks_hardlinks_and_loose_permissions_are_rejected(self):
        target = self.state / "target"
        write_private(target, "{}")
        self.config.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "regular file"):
            read_lan(self.state)
        self.config.unlink()
        os.link(target, self.config)
        with self.assertRaisesRegex(ValueError, "without links"):
            read_lan(self.state)
        self.config.unlink()
        write_private(self.config, "{}")
        self.config.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "owner-only"):
            read_lan(self.state)
        self.assertFalse(lan_status(self.state)["healthy"])

    def test_non_owner_file_and_symlinked_state_are_rejected(self):
        write_private(self.config, "{}")
        real_fstat = os.fstat
        def foreign_owner(fd):
            values = list(real_fstat(fd))
            values[4] = os.getuid() + 1
            return os.stat_result(values)
        with patch.object(network.os, "fstat", side_effect=foreign_owner), self.assertRaisesRegex(ValueError, "owner-only"):
            read_lan(self.state)
        linked = self.state.parent / "linked-state"
        linked.symlink_to(self.state, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "directory"):
            read_lan(linked)

    def test_actual_read_stays_bounded_if_file_grows_after_stat(self):
        write_private(self.config, "{}")
        real_read = os.read
        def grow_file(fd, length):
            with self.config.open("ab") as stream:
                stream.write(b" " * 9000)
            return real_read(fd, length)
        with patch.object(network.os, "read", side_effect=grow_file), self.assertRaisesRegex(ValueError, "size limit"):
            read_lan(self.state)

    def test_malformed_json_and_schema_are_safe_diagnostics(self):
        for data in ('{"secret": "DO_NOT_ECHO"', "[" * 1500 + "]" * 1500, "null", "[]",
                     '{"host": "DO_NOT_ECHO", "allow_subnet": null, "port": false, "cert": [], "key": {}}'):
            with self.subTest(data=data[:20]):
                write_private(self.config, data)
                result = lan_status(self.state)
                self.assertTrue(result["enabled"])
                self.assertFalse(result["healthy"])
                self.assertNotIn("DO_NOT_ECHO", json.dumps(result))


@unittest.skipUnless(shutil.which("openssl"), "OpenSSL is required for the TLS fixture")
class LANLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name).resolve() / "state"
        self.args = (self.state, "192.168.1.4", "192.168.1.0/24", 18788)

    def enable(self):
        self.ca, self.origin = setup_lan(*self.args)
        return read_lan(self.state)

    def test_repeated_setup_and_disable_reenable_reuse_identity(self):
        lan = self.enable()
        original = {path: path.read_bytes() for path in (self.ca, lan.cert, lan.key, self.state / "lan.json")}
        with patch.object(network, "_openssl", side_effect=AssertionError("must reuse existing certificate")):
            self.assertEqual(setup_lan(*self.args), (self.ca, self.origin))
        disable_lan(self.state)
        self.assertFalse(lan_status(self.state)["enabled"])
        self.assertEqual(setup_lan(*self.args), (self.ca, self.origin))
        self.assertEqual({path: path.read_bytes() for path in original}, original)
        with self.assertRaisesRegex(ValueError, "already configured"):
            setup_lan(self.state, "192.168.1.5", "192.168.1.0/24", 18788)

    def test_status_reports_identity_without_secrets_or_state_writes(self):
        lan = self.enable()
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns, p.stat().st_mode) for p in self.state.rglob("*") if p.is_file()}
        result = lan_status(self.state)
        self.assertTrue(result["enabled"])
        self.assertTrue(result["healthy"], result)
        self.assertEqual(result["origin"], self.origin)
        self.assertEqual(result["allow_subnet"], "192.168.1.0/24")
        self.assertGreater(result["certificate"]["expires_in_days"], 364)
        self.assertEqual(len(result["certificate"]["sha256_fingerprint"]), 64)
        self.assertEqual(len(result["ca_sha256_fingerprint"]), 64)
        self.assertNotIn("PRIVATE KEY", json.dumps(result))
        self.assertNotIn(str(lan.key), json.dumps(result))
        self.assertEqual(before, {p: (p.read_bytes(), p.stat().st_mtime_ns, p.stat().st_mode) for p in self.state.rglob("*") if p.is_file()})

    def test_generation_failure_leaves_no_partial_identity_and_can_retry(self):
        real_openssl = network._openssl
        def fail_leaf(*args, **kwargs):
            if args[0] == "x509":
                raise ValueError("simulated signing failure")
            return real_openssl(*args, **kwargs)
        with patch.object(network, "_openssl", side_effect=fail_leaf), self.assertRaisesRegex(ValueError, "simulated"):
            setup_lan(*self.args)
        self.assertFalse((self.state / "lan.json").exists())
        self.assertEqual([p.name for p in self.state.iterdir()], [".lan.lock"])
        self.enable().ssl_context()

    def test_partial_leaf_generation_recovers_without_changing_ca(self):
        lan = self.enable()
        ca = self.ca.read_bytes()
        ca_key = (lan.tls / "workbench-ca.key").read_bytes()
        disable_lan(self.state)
        lan.cert.unlink()
        setup_lan(*self.args)
        self.assertEqual(self.ca.read_bytes(), ca)
        self.assertEqual((lan.tls / "workbench-ca.key").read_bytes(), ca_key)
        self.assertTrue(lan_status(self.state)["healthy"])

    def test_reenable_recovers_invalid_retained_leaf(self):
        lan = self.enable()
        ca = self.ca.read_bytes()
        write_private(lan.cert, "damaged certificate")
        disable_lan(self.state)
        setup_lan(*self.args)
        self.assertTrue(lan_status(self.state)["healthy"])
        self.assertEqual(self.ca.read_bytes(), ca)

    def test_empty_old_setup_can_recover_but_incomplete_ca_is_preserved(self):
        self.state.mkdir(mode=0o700)
        tls = self.state / "tls-192.168.1.4"
        tls.mkdir(mode=0o700)
        lan = self.enable()
        original = self.ca.read_bytes()
        disable_lan(self.state)
        (lan.tls / "workbench-ca.key").unlink()
        with self.assertRaisesRegex(ValueError, "restore the original CA"):
            setup_lan(*self.args)
        self.assertEqual(self.ca.read_bytes(), original)
        self.assertFalse((self.state / "lan.json").exists())

    def test_concurrent_configuration_operations_fail_without_mutation(self):
        self.enable()
        before = (self.state / "lan.json").read_bytes()
        with network._configuration_lock(self.state):
            for operation in (lambda: setup_lan(*self.args), lambda: renew_lan(self.state), lambda: disable_lan(self.state)):
                with self.assertRaisesRegex(ValueError, "in progress"):
                    operation()
        self.assertEqual((self.state / "lan.json").read_bytes(), before)

    def test_renewal_retains_trusted_ca_and_reenable_uses_renewed_leaf(self):
        old = self.enable()
        ca = self.ca.read_bytes()
        old_certificate = old.cert.read_bytes()
        self.assertEqual(renew_lan(self.state), (self.ca, self.origin))
        current = read_lan(self.state)
        self.assertNotEqual(current.cert, old.cert)
        self.assertNotEqual(current.cert.read_bytes(), old_certificate)
        self.assertEqual(self.ca.read_bytes(), ca)
        old.ssl_context()
        current.ssl_context()
        disable_lan(self.state)
        setup_lan(*self.args)
        self.assertEqual(read_lan(self.state).cert, current.cert)
        for path in self.state.rglob("*"):
            self.assertEqual(path.stat().st_mode & 0o777, 0o700 if path.is_dir() else 0o600)

    def test_failed_renewal_does_not_break_enabled_certificate(self):
        original = self.enable()
        config = (self.state / "lan.json").read_bytes()
        real_write = network.write_private
        def fail_activation(path, data):
            if path.name == "lan.json":
                raise OSError("simulated activation failure")
            return real_write(path, data)
        with patch.object(network, "write_private", side_effect=fail_activation), self.assertRaises(OSError):
            renew_lan(self.state)
        self.assertEqual((self.state / "lan.json").read_bytes(), config)
        self.assertEqual(read_lan(self.state).cert, original.cert)
        read_lan(self.state).ssl_context()
        self.assertTrue(lan_status(self.state)["healthy"])

    def test_unsafe_key_and_tls_paths_are_rejected(self):
        lan = self.enable()
        lan.key.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "owner-only"):
            lan.ssl_context()
        lan.key.chmod(0o600)
        key = lan.key.read_bytes()
        lan.key.unlink()
        os.mkfifo(lan.key, mode=0o600)
        script = "from workbench.network import lan_status; import sys; assert not lan_status(sys.argv[1])['healthy']"
        result = subprocess.run([sys.executable, "-c", script, str(self.state)], timeout=5, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        lan.key.unlink()
        write_private(lan.key, key.decode())
        config = json.loads((self.state / "lan.json").read_text())
        config["cert"] = str(self.state / "outside.crt")
        write_private(self.state / "lan.json", json.dumps(config))
        with self.assertRaisesRegex(ValueError, "managed TLS directory"):
            read_lan(self.state)

    def test_wrong_certificate_identity_is_rejected_before_listening(self):
        lan = self.enable()
        config = json.loads((self.state / "lan.json").read_text())
        moved = self.state / "tls-192.168.1.5"
        lan.tls.rename(moved)
        config.update(host="192.168.1.5", cert=str(moved / "server.crt"), key=str(moved / "server.key"))
        write_private(self.state / "lan.json", json.dumps(config))
        with self.assertRaisesRegex(ValueError, "does not match"):
            read_lan(self.state).ssl_context()
        self.assertFalse(lan_status(self.state)["healthy"])

    def test_expired_certificate_is_reported_and_renewal_preserves_trust(self):
        lan = self.enable()
        ca = self.ca.read_bytes()
        config = self.state / "fixture.cnf"
        write_private(config, network._certificate_config(lan.host))
        csr = network._openssl("req", "-new", "-key", lan.key, "-config", config)
        # Explicit historical dates work across OpenSSL versions without relying
        # on zero-day certificates or the wall clock crossing a second boundary.
        request = self.state / "fixture.csr"
        write_private(request, csr.decode("ascii"))
        database = self.state / "fixture-index.txt"
        serial = self.state / "fixture-serial.txt"
        certificates = self.state / "fixture-certificates"
        write_private(database, "")
        write_private(serial, "02\n")
        certificates.mkdir(mode=0o700)
        write_private(config, config.read_text() + f"""
[ca]
default_ca = fixture_ca
[fixture_ca]
database = {database}
serial = {serial}
new_certs_dir = {certificates}
default_md = sha256
policy = fixture_policy
[fixture_policy]
commonName = supplied
""")
        expired = network._openssl("ca", "-batch", "-notext", "-config", config, "-in", request,
                                   "-cert", self.ca, "-keyfile", lan.tls / "workbench-ca.key",
                                   "-startdate", "20200101000000Z", "-enddate", "20200102000000Z",
                                   "-extensions", "server")
        write_private(lan.cert, expired.decode())
        with self.assertRaisesRegex(ValueError, "expired"):
            lan.ssl_context()
        result = lan_status(self.state)
        self.assertFalse(result["healthy"])
        self.assertLessEqual(result["certificate"]["expires_in_days"], 0)
        self.assertEqual(len(result["certificate"]["sha256_fingerprint"]), 64)
        renew_lan(self.state)
        self.assertTrue(lan_status(self.state)["healthy"])
        self.assertEqual(self.ca.read_bytes(), ca)

    def test_mismatched_and_encrypted_private_keys_fail_without_prompting(self):
        lan = self.enable()
        original = lan.key.read_bytes()
        replacement = network._openssl("genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048")
        write_private(lan.key, replacement.decode())
        with self.assertRaisesRegex(ValueError, "private key"):
            lan.ssl_context()
        encrypted = network._openssl("pkey", "-aes-256-cbc", "-passout", "pass:fixture-only", input=original)
        write_private(lan.key, encrypted.decode())
        script = "from workbench.network import lan_status; import sys; assert not lan_status(sys.argv[1])['healthy']"
        result = subprocess.run([sys.executable, "-c", script, str(self.state)],
                                timeout=5, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Enter PEM pass phrase", result.stderr)

    def test_mismatched_ca_pair_is_preserved_and_rejected_on_renewal(self):
        lan = self.enable()
        ca = self.ca.read_bytes()
        config = (self.state / "lan.json").read_bytes()
        replacement = network._openssl("genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048")
        ca_key = lan.tls / "workbench-ca.key"
        write_private(ca_key, replacement.decode())
        with self.assertRaisesRegex(ValueError, "do not match"):
            renew_lan(self.state)
        self.assertEqual(self.ca.read_bytes(), ca)
        self.assertEqual(ca_key.read_bytes(), replacement)
        self.assertEqual((self.state / "lan.json").read_bytes(), config)


@unittest.skipUnless(shutil.which("openssl"), "OpenSSL is required for the TLS fixture")
class TLSAccessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.state = self.root / "state"
        self.ca, _ = setup_lan(self.state, "192.168.1.4", "192.168.1.0/24", 18788)
        config = {"version": 1, "projects": {"demo": {"path": str(self.root), "name": "Demo"}},
                  "commands": {}, "providers": {"fixture": {"argv": ["/bin/echo"], "cost_class": "free"}}}
        self.owner = Workbench(self.state, config, 18787, terminals=FakeTerminals(), jobs=FakeJobs())
        self.server = TestServer(self.owner.application())
        await self.server.start_server(ssl=self.owner.lan.ssl_context())
        self.client = TestClient(self.server, cookie_jar=CookieJar(unsafe=True))
        await self.client.start_server()
        self.owner.lan.port = self.client.port
        self.owner.lan.origin = f"https://192.168.1.4:{self.client.port}"
        self.context = ssl.create_default_context(cafile=self.ca)
        self.options = {"ssl": self.context, "server_hostname": "192.168.1.4",
                        "headers": {"Host": f"192.168.1.4:{self.client.port}", "Origin": self.owner.lan.origin}}

    async def asyncTearDown(self):
        await self.client.close()
        self.temp.cleanup()

    async def test_tls_requires_trust_and_allowed_peer(self):
        with self.assertRaises(ClientConnectorCertificateError):
            await self.client.get("/")
        self.assertEqual((await self.client.get("/", **self.options)).status, 403)
        self.assertEqual(self.ca.stat().st_mode & 0o777, 0o600)
        self.assertEqual(read_lan(self.state).host, "192.168.1.4")

    async def test_secure_login_logout_and_cross_transport_replay(self):
        # Loopback fixture stands in for a permitted LAN peer after testing the
        # actual rejection above. TLS certificate and hostname validation stay on.
        with patch.object(self.owner.lan, "accepts_peer", return_value=True):
            reply = await self.client.post("/api/login", json={"token": self.owner.token}, **self.options)
            self.assertEqual(reply.status, 200, await reply.text())
            cookie = reply.cookies["__Host-harness_workbench"]
            self.assertTrue(cookie["secure"])
            self.assertTrue(cookie["httponly"])
            self.assertFalse(cookie["domain"])
            state = await (await self.client.get("/api/state", **self.options)).json()
            self.assertEqual((await self.client.post("/api/open-ticket", json={"token": self.owner.token}, **self.options)).status, 403)
            ticket = self.owner.auth.issue_ticket("local")
            self.assertEqual((await self.client.post("/api/connect", json={"ticket": ticket}, **self.options)).status, 401)
            self.assertTrue(self.owner.auth.consume_ticket(ticket, "local"))
            ticket = self.owner.auth.issue_ticket(self.owner.lan.origin)
            self.assertEqual((await self.client.post("/api/connect", json={"ticket": ticket}, **self.options)).status, 200)
            state = await (await self.client.get("/api/state", **self.options)).json()
            options = {**self.options, "headers": {**self.options["headers"], "X-CSRF-Token": state["csrf_token"]}}
            self.assertEqual((await self.client.post("/api/logout", **options)).status, 200)
            self.assertEqual((await self.client.get("/api/state", **self.options)).status, 401)

    async def test_wrong_origin_and_host_rejected_even_with_permitted_peer(self):
        with patch.object(self.owner.lan, "accepts_peer", return_value=True):
            for headers in ({"Host": "evil.example"}, {**self.options["headers"], "Origin": "http://127.0.0.1:18787"}):
                options = {**self.options, "headers": headers}
                self.assertEqual((await self.client.get("/", **options)).status, 403)


if __name__ == "__main__":
    unittest.main()
