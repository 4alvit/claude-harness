"""Temporary preferences preserve defaults and historical identities."""
import datetime as dt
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
        ref = model_policy.gateway_policy.gateway_ref('north')
        self.assertFalse(policy.is_temporary(ref))
        self.assertTrue(model_policy.known_model_ref(ref))
        self.assertEqual(model_policy.resolve_alias(ref)[0], 'gateway:north')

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


if __name__ == '__main__':
    unittest.main()
