"""LAN policy and real TLS transport fixtures; no external connections."""
import json
from pathlib import Path
import shutil
import ssl
import tempfile
import unittest
from unittest.mock import patch

from aiohttp import CookieJar, ClientConnectorCertificateError
from aiohttp.test_utils import TestClient, TestServer

from workbench.network import LAN, read_lan, setup_lan, validate_address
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
