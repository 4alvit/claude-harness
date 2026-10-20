"""Independent boundary checks for temporary routes; no live model requests."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import datetime as dt
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import httpx2
import model_policy
import temporary_model_policy as policy
import temporary_model_runtime as runtime


class LeaseFixture:
    def fixture(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "private" / "leases.json"
        self.now = dt.datetime(2026, 10, 20, tzinfo=dt.timezone.utc).timestamp()
        self.clock = self.enterContext(mock.patch.object(policy.time, "time", return_value=self.now))
        self.enterContext(mock.patch.dict(os.environ, {policy.CONFIG_ENV: str(self.path)}))
        self.enterContext(mock.patch.object(policy, "ollama_catalog", return_value={
            "source": policy.OLLAMA_CATALOG, "fresh": True, "pricing_verified": False,
            "fetched_at": "2026-10-20T00:00:00Z", "age_seconds": 0,
        }))
        self.created = policy.enable_ollama(["workspace"])
        self.lease = policy.find(self.created["selector"])
        self.binding = policy.binding(self.lease)
        self.selection = {"temporary_runtime": self.binding}

    def save(self, value):
        self.path.write_text(json.dumps(value), encoding="utf-8")
        self.path.chmod(0o600)

    def openrouter_lease(self, expires_at="2026-10-21T00:00:00Z"):
        row = {
            "id": "example/synthetic-free",
            "pricing": {"prompt": "0", "completion": "0", "request": "0"},
            "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
            "supported_parameters": ["tools", "tool_choice"],
            "context_length": 65536,
            "top_provider": {"context_length": 65536, "max_completion_tokens": 4096},
        }
        snapshot = {
            "schema_version": 1, "source": model_policy.CATALOG_URL,
            "data": [row], "fetched_at": "2026-10-20T00:00:00+00:00",
        }
        with mock.patch.object(model_policy, "load_catalog", return_value=snapshot):
            created = policy.enable_openrouter(row["id"], expires_at, ["workspace"])
        return policy.find(created["selector"]), snapshot


class TemporaryLeaseBoundaries(LeaseFixture, unittest.TestCase):
    def setUp(self):
        self.fixture()

    def test_expired_default_reverts_but_explicit_pin_is_rejected(self):
        self.assertEqual(model_policy.default_model("workspace"), self.created["selector"])
        normal = model_policy.select_model("north", "workspace", offline=True)
        self.assertEqual(normal["alias"], "north")
        self.clock.return_value = policy._timestamp(self.binding["effective_cutoff"])
        self.assertEqual(model_policy.default_model("workspace"), "north")
        with self.assertRaises(model_policy.ModelPolicyError):
            model_policy.select_model(self.created["selector"], "workspace", offline=True)
        self.assertEqual(policy.find(self.created["selector"], require_active=False), self.lease)

    def test_binding_is_invalidated_by_every_changed_lease_field(self):
        original = policy.load()
        for key, value in (
            ("enabled", False),
            ("priority", self.lease["priority"] + 1),
            ("profiles", ["research"]),
            ("expires_at", "2026-10-22T22:59:00Z"),
        ):
            with self.subTest(field=key):
                altered = deepcopy(original)
                altered["leases"][0][key] = value
                self.save(altered)
                with self.assertRaises(policy.TemporaryModelError):
                    policy.verify_binding(self.binding)
        self.save(original)
        self.assertEqual(policy.verify_binding(self.binding), self.lease)

    def test_renewal_cannot_reinterpret_old_binding(self):
        policy.disable(self.lease["lease_id"])
        newer = policy.enable_ollama(["workspace"], priority=999)
        self.assertNotEqual(newer["lease_id"], self.lease["lease_id"])
        self.assertEqual(model_policy.default_model("workspace"), newer["selector"])
        with self.assertRaises(policy.TemporaryModelError):
            policy.verify_binding(self.binding)

    def test_changed_contract_with_valid_new_identity_cannot_resolve_old_selector(self):
        config = policy.load()
        changed = config["leases"][0]
        changed["expires_at"] = "2026-10-22T22:59:00Z"
        changed["lease_id"] = policy.lease_id(changed)
        self.assertNotEqual(changed["lease_id"], self.lease["lease_id"])
        self.save(config)
        self.assertEqual(policy.find(policy.selector(changed)), changed)
        with self.assertRaises(policy.TemporaryModelError):
            policy.find(self.created["selector"])
        with self.assertRaises(policy.TemporaryModelError):
            policy.verify_binding(self.binding)

    def test_alternate_environment_does_not_rebind_existing_selection(self):
        with mock.patch.dict(os.environ, {
            policy.CONFIG_ENV: str(self.path.parent / "other.json")
        }):
            self.assertEqual(policy.verify_binding(self.binding), self.lease)
            self.assertEqual(model_policy.default_model("workspace"), "north")

    def test_config_file_symlink_fifo_and_hardlink_are_rejected(self):
        original = self.path.read_bytes()
        real = self.path.with_name("real.json")
        self.path.rename(real)
        self.path.symlink_to(real)
        with self.assertRaises((ValueError, OSError)):
            policy.load()
        self.path.unlink()
        os.mkfifo(self.path, 0o600)
        with self.assertRaises((ValueError, OSError)):
            policy.load()
        self.path.unlink()
        os.link(real, self.path)
        with self.assertRaises((ValueError, OSError)):
            policy.load()
        self.path.unlink()
        self.path.write_bytes(original)
        self.path.chmod(0o600)
        self.assertEqual(policy.load()["leases"], [self.lease])

    def test_lock_file_fifo_and_hardlink_are_rejected_without_state_change(self):
        lock = self.path.with_suffix(".lock")
        original = self.path.read_bytes()
        lock.unlink(missing_ok=True)
        os.mkfifo(lock, 0o600)
        with self.assertRaises((ValueError, OSError)):
            policy.disable(self.lease["lease_id"])
        self.assertEqual(self.path.read_bytes(), original)
        lock.unlink()
        os.link(self.path, lock)
        with self.assertRaises((ValueError, OSError)):
            policy.disable(self.lease["lease_id"])
        self.assertEqual(self.path.read_bytes(), original)

    def test_concurrent_registration_retains_all_distinct_leases(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            added = list(pool.map(lambda _: policy.enable_ollama(["workspace"]), range(8)))
        persisted = policy.load()["leases"]
        self.assertEqual(len(persisted), 9)
        self.assertEqual(len({item["lease_id"] for item in persisted}), 9)
        self.assertTrue({item["lease_id"] for item in added} <= {
            item["lease_id"] for item in persisted
        })

    def test_openrouter_requires_all_advertised_prices_to_be_zero(self):
        lease, snapshot = self.openrouter_lease()
        for prices in (
            {"prompt": "0", "completion": "0", "request": "0.0001"},
            {"prompt": "0", "completion": "0", "request": {"amount": "0"}},
            {"prompt": "0", "completion": "NaN"},
            {"prompt": "0"},
        ):
            with self.subTest(prices=prices):
                changed = deepcopy(snapshot)
                changed["data"][0]["pricing"] = prices
                with mock.patch.object(model_policy, "load_catalog", return_value=changed) as fetch:
                    with self.assertRaises(ValueError):
                        policy.openrouter_row(lease["model_id"])
                    fetch.assert_called_once_with(refresh=True)

    def test_explicit_normal_model_does_not_bypass_profile_validation(self):
        with self.assertRaises(model_policy.ModelPolicyError):
            model_policy.select_model("north", "not-a-profile", offline=True)

    def test_dates_require_explicit_utc_time_not_only_date_and_z(self):
        for timestamp in ("2026-10-22Z", "2026-10-22+00:00Z", "2026-10-22T23:59:00"):
            with self.subTest(timestamp=timestamp), self.assertRaises(policy.TemporaryModelError):
                policy._timestamp(timestamp)
        self.assertEqual(
            policy._timestamp("2026-10-22T23:59:00Z"),
            dt.datetime(2026, 10, 22, 23, 59, tzinfo=dt.timezone.utc).timestamp(),
        )

    def test_malformed_openrouter_capabilities_fail_as_policy_errors(self):
        lease, original = self.openrouter_lease()
        changes = (
            {"architecture": None},
            {"architecture": {"input_modalities": "text", "output_modalities": ["text"]}},
            {"architecture": {"input_modalities": ["text"], "output_modalities": None}},
            {"supported_parameters": "tools tool_choice"},
            {"supported_parameters": [{"name": "tools"}]},
            {"top_provider": {"context_length": 65536, "max_completion_tokens": None}},
        )
        for change in changes:
            with self.subTest(change=change):
                snapshot = deepcopy(original)
                snapshot["data"][0].update(change)
                with mock.patch.object(model_policy, "load_catalog", return_value=snapshot):
                    with self.assertRaises(ValueError):
                        policy.openrouter_row(lease["model_id"])

    def test_malformed_optional_lease_file_does_not_hide_normal_route_evidence(self):
        import model_health

        health_file = self.path.parent / "health.jsonl"
        event = {
            "recorded_at": "2026-10-20T00:00:00Z", "run_id": "normal-before-error",
            "kind": "proxy_request", "request_kind": "inference", "alias": "north",
            "catalog_id": model_policy.REGISTRY["north"]["id"],
            "fcc_model": "open_router/" + model_policy.REGISTRY["north"]["id"],
            "status": "http_response", "http_status": 200,
            "response_state": "complete", "response_terminal_observed": True,
            "response_body_complete": True, "response_model_matches_requested": True,
            "response_observation_limited": False,
        }
        health_file.write_text(json.dumps(event) + "\n", encoding="utf-8")
        self.path.write_text("{malformed optional configuration", encoding="utf-8")
        result = model_health.summarize_health(health_file, model="north", now=self.now)
        self.assertEqual(len(result["observations"]), 1)
        self.assertEqual(result["observations"][0]["route"], "north")
        self.assertTrue(result["observations"][0]["response_body_complete"])


class TemporaryTransportBoundaries(LeaseFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fixture()

    def request(self, lease=None, **fields):
        chosen = lease or self.lease
        return httpx2.Request(
            "POST", runtime.BASE_URLS[chosen["provider"]] + "/chat/completions",
            headers={"authorization": "Bearer synthetic-only"},
            json={"model": chosen["model_id"], "messages": [], "max_tokens": 128, **fields},
        )

    def transport(self, lease=None, *, status=200):
        seen = []

        async def send(request):
            seen.append(request)
            return httpx2.Response(status, content=b"synthetic-body")

        transport = runtime.TemporaryTransport(
            lease or self.lease, transport=httpx2.MockTransport(send)
        )
        self.addAsyncCleanup(transport.aclose)
        return transport, seen

    async def test_expiry_between_admission_and_send_does_not_dispatch(self):
        transport, seen = self.transport()
        with runtime.request_scope(self.selection) as metrics:
            self.clock.return_value = policy._timestamp(self.binding["effective_cutoff"])
            response = await transport.handle_async_request(self.request())
        self.assertEqual(response.status_code, 400)
        self.assertEqual(seen, [])
        self.assertEqual(metrics["temporary_attempt_count"], 0)

    async def test_disabled_old_selection_cannot_dispatch_new_preferred_lease(self):
        transport, seen = self.transport()
        with runtime.request_scope(self.selection):
            policy.disable(self.lease["lease_id"])
            policy.enable_ollama(["workspace"], priority=999)
            response = await transport.handle_async_request(self.request())
        self.assertEqual(response.status_code, 400)
        self.assertEqual(seen, [])

    async def test_conflicting_output_limits_are_rejected_before_send(self):
        transport, seen = self.transport()
        with runtime.request_scope(self.selection):
            response = await transport.handle_async_request(
                self.request(max_tokens=128, max_completion_tokens=999999)
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(seen, [])

    async def test_single_use_request_body_is_reconstructed_after_validation(self):
        body = json.dumps({
            "model": self.lease["model_id"], "messages": [], "max_tokens": 128,
        }).encode()

        class OnePassBody(httpx2.AsyncByteStream):
            used = False

            async def __aiter__(self):
                if not self.used:
                    self.used = True
                    yield body

        request = httpx2.Request(
            "POST", runtime.BASE_URLS[self.lease["provider"]] + "/chat/completions",
            headers={"authorization": "Bearer synthetic-only"}, stream=OnePassBody(),
        )
        transport, seen = self.transport()
        with runtime.request_scope(self.selection):
            response = await transport.handle_async_request(request)
            await response.aread()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(seen), 1)
        self.assertEqual(
            json.loads(seen[0].content),
            {**json.loads(body), "reasoning_effort": "low"},
        )

    async def test_nonfinite_json_is_rejected_before_send(self):
        body = (
            '{"model":"' + self.lease["model_id"] +
            '","messages":[],"max_tokens":128,"temperature":NaN}'
        ).encode()
        request = httpx2.Request(
            "POST", runtime.BASE_URLS[self.lease["provider"]] + "/chat/completions",
            headers={"authorization": "Bearer synthetic-only"}, content=body,
        )
        transport, seen = self.transport()
        with runtime.request_scope(self.selection):
            response = await transport.handle_async_request(request)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(seen, [])

    async def test_upstream_error_is_not_replayed_or_replaced(self):
        transport, seen = self.transport(status=429)
        with runtime.request_scope(self.selection) as metrics:
            first = await transport.handle_async_request(self.request())
            second = await transport.handle_async_request(self.request())
        self.assertEqual(first.status_code, 400)
        self.assertEqual(second.status_code, 400)
        self.assertEqual(len(seen), 1)
        self.assertEqual(metrics["temporary_attempt_count"], 1)
        self.assertNotIn("synthetic-body", (await first.aread()).decode())

    async def test_model_and_routing_overrides_are_rejected(self):
        for fields in (
            {"model": "different-model"}, {"models": [self.lease["model_id"], "paid-model"]},
            {"provider": {"allow_fallbacks": True}}, {"route": "fallback"},
        ):
            with self.subTest(fields=fields):
                transport, seen = self.transport()
                with runtime.request_scope(self.selection):
                    response = await transport.handle_async_request(self.request(**fields))
                self.assertEqual(response.status_code, 400)
                self.assertEqual(seen, [])

    async def test_openrouter_price_change_before_dispatch_stops_request(self):
        lease, snapshot = self.openrouter_lease()
        snapshot["data"][0]["pricing"]["completion"] = "0.00001"
        transport, seen = self.transport(lease)
        selection = {"temporary_runtime": policy.binding(lease)}
        with runtime.request_scope(selection):
            with mock.patch.object(model_policy, "load_catalog", return_value=snapshot) as fetch:
                response = await transport.handle_async_request(self.request(lease))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(seen, [])
        fetch.assert_called_once_with(refresh=True)

    async def test_cutoff_during_stream_closes_without_delivering_late_chunk(self):
        clock, cutoff = self.clock, policy._timestamp(self.binding["effective_cutoff"])

        class LateStream(httpx2.AsyncByteStream):
            closed = False

            async def __aiter__(self):
                clock.return_value = cutoff
                yield b"must-not-be-delivered"

            async def aclose(self):
                self.closed = True

        stream = LateStream()

        async def send(request):
            return httpx2.Response(200, stream=stream)

        transport = runtime.TemporaryTransport(self.lease, transport=httpx2.MockTransport(send))
        self.addAsyncCleanup(transport.aclose)
        with runtime.request_scope(self.selection):
            response = await transport.handle_async_request(self.request())
            with self.assertRaises(policy.TemporaryModelError):
                await response.aread()
        self.assertTrue(stream.closed)

    async def test_admitted_headers_cannot_gain_extended_lease_after_proxy_restart(self):
        import httpx
        from fcc_vision_server import ModelRoutingMiddleware

        lease, snapshot = self.openrouter_lease("2026-10-20T01:00:00Z")
        self.enterContext(mock.patch.object(model_policy, "load_catalog", return_value=snapshot))
        original = model_policy.select_model(policy.selector(lease), "workspace")
        config = policy.load()
        headers = dict(
            line.split(": ", 1)
            for line in model_policy.custom_headers(original, "before-restart").splitlines()
        )

        # The new process sees a changed same-ID lease, while the old client
        # keeps exactly the headers admitted for its original finite window.
        config["leases"][1]["expires_at"] = "2026-10-20T02:00:00Z"
        self.save(config)
        self.clock.return_value = self.now + 90 * 60
        reached_application = []

        async def app(scope, receive, send):
            reached_application.append(True)
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"{}", "more_body": False})

        wrapped = ModelRoutingMiddleware(
            app, health_path=self.path.parent / "health.jsonl",
            temporary_lease_ids=[lease["lease_id"]],
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=wrapped), base_url="http://testserver"
        ) as client:
            response = await client.post("/v1/messages", headers=headers, json={
                "model": "haiku", "max_tokens": 128,
                "messages": [{"role": "user", "content": "synthetic"}],
            })
        self.assertGreaterEqual(response.status_code, 400)
        self.assertEqual(reached_application, [])


if __name__ == "__main__":
    unittest.main()
