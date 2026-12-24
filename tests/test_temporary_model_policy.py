"""Temporary preferences preserve defaults and historical identities."""
import datetime as dt
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import model_policy
import temporary_model_policy as policy
OLLAMA_CATALOG_LOADER = policy.ollama_catalog


class TemporaryPolicyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'private' / 'leases.json'
        self.enterContext(patch.dict(os.environ, {policy.CONFIG_ENV: str(self.path)}))
        self.now = dt.datetime(2026, 10, 20, tzinfo=dt.timezone.utc).timestamp()
        self.clock = self.enterContext(patch.object(policy.time, 'time', return_value=self.now))
        self.catalog = self.enterContext(patch.object(policy, 'ollama_catalog', return_value={
            'source': policy.OLLAMA_CATALOG, 'fetched_at': '2026-10-20T00:00:00Z',
            'fresh': True, 'pricing_verified': False}))

    def test_priority_is_profile_scoped_and_expiry_restores_original_defaults(self):
        baseline = {profile: model_policy.default_model(profile) for profile in ('workspace', 'observe', 'research')}
        first = policy.enable_ollama(['workspace'], priority=1)
        second = policy.enable_ollama(['workspace'], priority=10)
        self.assertEqual(model_policy.default_model('workspace'), second['selector'])
        for profile in ('observe', 'research'):
            self.assertEqual(model_policy.default_model(profile), baseline[profile])
        policy.disable(second['lease_id'])
        self.assertEqual(model_policy.default_model('workspace'), first['selector'])
        original = self.path.read_bytes()
        self.clock.return_value = policy._timestamp(first['effective_cutoff'])
        self.assertEqual(model_policy.default_model('workspace'), baseline['workspace'])
        self.assertEqual(original, self.path.read_bytes())
        self.assertTrue(model_policy.known_model_ref(first['fcc_model']))
        with self.assertRaises(model_policy.ModelPolicyError):
            model_policy.select_model(first['fcc_model'], 'workspace')

    def test_live_selection_records_bounded_capabilities_but_not_free_price_verification(self):
        created = policy.enable_ollama(['workspace'])
        selected = model_policy.select_model(created['selector'], 'workspace')
        self.assertEqual(selected['fcc_model'], created['fcc_model'])
        self.assertTrue(selected['inference_allowed'])
        self.assertFalse(selected['catalog']['pricing_verified'])
        self.assertEqual(selected['context_limits']['context_length'], 65536)
        self.assertEqual(selected['context_limits']['max_completion_tokens'], 4096)
        self.assertEqual(selected['configured_fallbacks'], [])
        self.assertIsNone(selected['resolved_upstream_model'])
        with self.assertRaises(model_policy.ModelPolicyError):
            model_policy.select_model(created['selector'], 'research')
        calls = self.catalog.call_count
        offline = model_policy.select_model(created['selector'], 'workspace', offline=True)
        self.assertFalse(offline['inference_allowed'])
        self.assertEqual(self.catalog.call_count, calls)

    def test_zenmux_offer_is_pinned_to_one_model_and_defaults_all_fcc_profiles(self):
        profiles = sorted(model_policy.PROFILES)
        defaults = {profile: model_policy.default_model(profile) for profile in profiles}
        until = "2026-10-26T00:00:00Z"
        created = policy.enable_zenmux(profiles, until, priority=200,
                                       provider_credit_limit_usd="0.00",
                                       confirm_provider_credit_limit=True)
        self.assertEqual(created["provider"], "zenmux")
        self.assertEqual(created["model_id"], policy.ZENMUX_MODEL)
        self.assertEqual(created["expires_at"], until)
        self.assertEqual(created["profiles"], profiles)
        self.assertEqual((created["context_length"], created["max_completion_tokens"]), (65536, 4096))
        self.assertFalse(created["persistent_defaults_changed"])
        for profile in profiles:
            with self.subTest(profile=profile):
                self.assertEqual(model_policy.default_model(profile), created["selector"])
        selected = model_policy.select_model(created["selector"], "workspace")
        self.assertTrue(selected["inference_allowed"])
        self.assertEqual(selected["input_modalities"], ["text", "image"])
        self.assertEqual(selected["supported_parameters"], ["tools", "tool_choice"])
        self.assertFalse(selected["catalog"]["pricing_verified"])
        self.assertFalse(selected["catalog"]["fresh"])
        self.assertEqual(selected["configured_fallbacks"], [])
        policy.disable(created["lease_id"])
        for profile in profiles:
            self.assertEqual(model_policy.default_model(profile), defaults[profile])
        self.catalog.assert_not_called()

    def test_zenmux_offer_requires_exact_slug_and_maximum_six_day_window(self):
        created = policy.enable_zenmux(["workspace"], "2026-10-26T00:00:00Z",
                                       provider_credit_limit_usd="0.00",
                                       confirm_provider_credit_limit=True)
        lease = policy.find(created["selector"])
        for changes in (
                {"model_id": "deepseek/other-model"},
                {"source_url": "https://example.invalid/model"},
                {"expires_at": "2026-10-26T00:00:01Z"},
        ):
            changed = {**lease, **changes}
            changed["lease_id"] = policy.lease_id(changed)
            with self.subTest(changes=changes), self.assertRaises(policy.TemporaryModelError):
                policy._validate_lease(changed)

    def test_new_lease_accepts_submicrosecond_clock_rounding(self):
        self.clock.return_value = self.now + 0.1234567
        created = policy.enable_zenmux(
            ["workspace"], "2026-10-26T00:00:00Z",
            provider_credit_limit_usd="0.01", confirm_provider_credit_limit=True)
        self.assertTrue(created["active"])

    def test_zenmux_fallback_plan_uses_only_fresh_exact_free_capable_routes(self):
        created = policy.enable_zenmux(["workspace"], "2026-10-26T00:00:00Z",
                                       provider_credit_limit_usd="0.00",
                                       confirm_provider_credit_limit=True)
        selection = model_policy.select_model(created["selector"], "workspace")
        rows = [
            {"id": f"{namespace}/{name}:free", "pricing": {"prompt": "0", "completion": "0"},
             "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
             "supported_parameters": ["tools", "tool_choice"], "context_length": 65536,
             "top_provider": {"context_length": 65536, "max_completion_tokens": 8192}}
            for namespace, name in (("free-a", "one"), ("free-b", "two"), ("free-c", "three"))
        ]
        snapshot = {"schema_version": 1, "source": model_policy.CATALOG_URL,
                    "fetched_at": "2026-10-20T00:00:00+00:00", "sha256": "a" * 64, "data": rows}
        with patch.object(model_policy, "_cached_catalog", return_value=snapshot):
            plan = policy.automatic_zenmux_free_fallback_plan(
                selection, require_image=True, input_token_estimate=1024,
                output_tokens=1024, continued=False, rotation_key="run.request")
        self.assertTrue(plan["enabled"])
        self.assertEqual(plan["primary_model"], policy.ZENMUX_MODEL)
        self.assertEqual(len(plan["fallback_models"]), 2)
        self.assertEqual(len(set(plan["fallback_models"])), 2)
        self.assertTrue(all(model_policy.is_exact_free_model_id(item) for item in plan["fallback_models"]))
        self.assertTrue(plan["require_image"])
        self.assertEqual(plan["attempt_limit"], 3)
        stale = {**snapshot, "fetched_at": "2026-10-19T00:00:00+00:00"}
        with patch.object(model_policy, "_cached_catalog", return_value=stale):
            blocked = policy.automatic_zenmux_free_fallback_plan(
                selection, require_image=False, input_token_estimate=1,
                output_tokens=1, continued=False, rotation_key="run.other")
        self.assertFalse(blocked["enabled"])
        self.assertEqual(blocked["fallback_models"], [])

    def test_rechecks_deadline_after_catalog_before_persisting(self):
        def expire():
            self.clock.return_value = policy._timestamp(policy.OLLAMA_EXPIRES)
            return {}
        self.catalog.side_effect = expire
        with self.assertRaises(policy.TemporaryModelError):
            policy.enable_ollama(['workspace'])
        self.assertFalse(self.path.exists())

    def test_invalid_contracts_never_fetch_or_write(self):
        for profiles, priority in (([], 100), (['bad'], 100), (['workspace', 'workspace'], 100),
                                   (['workspace'], True), (['workspace'], 1001)):
            with self.subTest(profiles=profiles, priority=priority):
                with self.assertRaises(policy.TemporaryModelError):
                    policy.enable_ollama(profiles, priority=priority)
        self.catalog.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_explicit_models_still_require_valid_profile_and_timestamps(self):
        for model in ('north', 'local', 'temporary:' + 'a' * 32):
            with self.assertRaises(model_policy.ModelPolicyError):
                model_policy.select_model(model, 'unknown-profile', offline=True)
        for stamp in ('2026-10-21Z', '2026-10-21 00:00:00Z', '2026-10-21T00:00:00+00:00', '2026-10-21T99:00:00Z'):
            with self.assertRaises(policy.TemporaryModelError):
                policy._timestamp(stamp)

    def test_gateway_model_is_not_a_temporary_lease(self):
        ref = model_policy.gateway_policy.gateway_ref('nemotron')
        self.assertFalse(policy.is_temporary(ref))
        self.assertTrue(model_policy.known_model_ref(ref))
        self.assertEqual(model_policy.resolve_alias(ref)[0], 'gateway:nemotron')

    def test_lease_id_binds_contract_even_after_restart(self):
        created = policy.enable_ollama(['workspace'])
        document = policy.load()
        document['leases'][0]['expires_at'] = '2026-10-21T00:00:00Z'
        self.path.write_text(json.dumps(document))
        with self.assertRaises(policy.TemporaryModelError):
            policy.find(created['selector'])
        document['leases'][0]['lease_id'] = policy.lease_id(document['leases'][0])
        self.path.write_text(json.dumps(document))
        with self.assertRaises(policy.TemporaryModelError):
            policy.find(created['selector'])
        replacement = policy.load()['leases'][0]
        self.assertNotEqual(policy.selector(replacement), created['selector'])

    def test_reasoning_preset_creates_new_identity_without_changing_old_contract(self):
        conservative = policy.enable_ollama(['workspace'])
        old_lease = policy.find(conservative['selector'])
        old_binding = policy.binding(old_lease)
        reasoning = policy.enable_ollama(['workspace'], capacity_preset='reasoning')
        self.assertNotEqual(reasoning['lease_id'], conservative['lease_id'])
        self.assertEqual(policy.verify_binding(old_binding), old_lease)
        self.assertEqual(policy.load()['leases'][0], old_lease)
        for created, context, output, seconds in ((conservative, 65536, 4096, 30), (reasoning, 131072, 8192, 90)):
            selected = model_policy.select_model(created['selector'], 'workspace')
            self.assertEqual(selected['context_limits']['context_length'], context)
            self.assertEqual(selected['context_limits']['max_completion_tokens'], output)
            self.assertEqual(selected['header_timeout_seconds'], seconds)
            self.assertEqual(selected['capacity_preset'], created['capacity_preset'])

    def test_arbitrary_mismatched_and_openrouter_reasoning_capacity_are_rejected(self):
        lease = policy.find(policy.enable_ollama(['workspace'])['selector'])
        for context, output in ((131072, 4096), (65536, 8192), (131073, 8192), (True, 4096)):
            changed = {**lease, 'context_length': context, 'max_completion_tokens': output}
            changed['lease_id'] = policy.lease_id(changed)
            with self.subTest(context=context, output=output), self.assertRaises(policy.TemporaryModelError):
                policy._validate_lease(changed)
        changed = {**lease, 'provider': 'open_router', 'model_id': 'test/model',
                   'source_url': policy.OPENROUTER_SOURCE, 'context_length': 131072, 'max_completion_tokens': 8192}
        changed['lease_id'] = policy.lease_id(changed)
        with self.assertRaises(policy.TemporaryModelError):
            policy._validate_lease(changed)
        for preset in ('automatic', None, [], 8192):
            with self.subTest(preset=preset), self.assertRaises(policy.TemporaryModelError):
                policy.enable_ollama(['workspace'], capacity_preset=preset)

    def test_catalog_capacity_change_blocks_registration_and_admission(self):
        reasoning = policy.enable_ollama(['workspace'], capacity_preset='reasoning')
        for limits in ({'context_length': 65536}, {'max_completion_tokens': 4096},
                       {'context_length': True}, []):
            self.catalog.return_value = {'advertised_limits': limits}
            with self.subTest(limits=limits):
                with self.assertRaises(policy.TemporaryModelError):
                    policy.enable_ollama(['workspace'], capacity_preset='reasoning')
                with self.assertRaises(model_policy.ModelPolicyError):
                    model_policy.select_model(reasoning['selector'], 'workspace')
        self.assertEqual(len(policy.load()['leases']), 1)

    def test_real_catalog_parser_distinguishes_missing_capacity_from_explicit_limits(self):
        row = {'name': policy.OLLAMA_MODEL, 'capabilities': ['completion', 'tools', 'vision']}
        def load(changes):
            response = io.BytesIO(json.dumps({'models': [{**row, **changes}]}).encode())
            response.headers = {}
            with patch.object(policy.urllib.request, 'build_opener') as opener:
                opener.return_value.open.return_value = response
                return OLLAMA_CATALOG_LOADER()
        missing = load({'max_tokens': 1000000})
        self.assertFalse(missing['capacity_verified'])
        self.assertEqual(missing['advertised_limits'], {'context_length': None, 'max_completion_tokens': None})
        known = load({'model_info': {'minimax-m3.context_length': 1000000}, 'max_output_tokens': 8192})
        self.assertTrue(known['capacity_verified'])
        self.assertEqual(known['advertised_limits'], {'context_length': 1000000, 'max_completion_tokens': 8192})
        for change in ({'context_length': False}, {'max_output_tokens': '8192'}, {'model_info': []}):
            with self.subTest(change=change), self.assertRaises(policy.TemporaryModelError):
                load(change)


if __name__ == '__main__':
    unittest.main()
