"""Readiness must explain blocked downloads without starting work or spending."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from refresh import RefreshManager, atomic_json
import apify_refresh
from test_apify_refresh import FakeFactory, TOKEN, TODAY, paid_allowance


KEY = 'synthetic_refresh_credential_only'


class RefreshReadinessTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.manager = RefreshManager(Path(self.folder.name))

    def test_readiness_is_shared_by_status_and_provider(self):
        provider = self.manager.provider_status()['refresh_readiness']
        self.assertEqual(provider, self.manager.status()['refresh_readiness'])
        self.assertEqual(provider['code'], 'unconfigured')
        self.assertFalse(provider['can_refresh'])
        self.assertFalse(provider['network_required'])

    def test_blocked_paid_states_never_start_a_worker_or_modify_grant(self):
        self.manager.configure({'provider_kind': 'apify', 'api_key': KEY})
        original = self.manager.config_path.read_bytes()
        for state in ['disabled', 'expired', 'completed', 'paused', 'exhausted', 'invalid']:
            with self.subTest(state=state), patch('refresh.public_apify_allowance',
                    return_value={'mode': 'paid', 'state': state}), patch('refresh.threading.Thread') as thread:
                status = self.manager.start()
                self.assertEqual(status['refresh_readiness']['code'], state)
                self.assertFalse(status['refresh_readiness']['can_refresh'])
                self.assertEqual(status['state'], 'error')
                thread.assert_not_called()
                self.assertEqual(self.manager.config_path.read_bytes(), original)
                self.assertFalse((self.manager.data / 'apify-state.json').exists())

    def test_cached_publication_starts_without_claiming_an_api_download(self):
        self.manager.configure({'provider_kind': 'apify', 'api_key': KEY})
        with patch('refresh.public_apify_allowance', return_value={'mode': 'paid', 'state': 'publication_pending'}), \
                patch('refresh.threading.Thread') as thread:
            ready = self.manager.provider_status()['refresh_readiness']
            self.assertTrue(ready['can_refresh'])
            self.assertFalse(ready['network_required'])
            self.assertEqual(ready['action_label'], 'Publish downloaded sales')
            status = self.manager.start()
            thread.return_value.start.assert_called_once()
            self.assertIn('Publishing', status['message'])
            self.assertEqual(status['refresh_readiness']['code'], 'running')
            self.manager.start()
            thread.return_value.start.assert_called_once()
        self.manager.operation_lock.release()

    def test_free_credit_reservations_survive_and_block_before_dispatch(self):
        self.manager.configure({'provider_kind': 'apify', 'api_key': KEY,
                                'apify_free_plan_verified': True})
        with patch('apify_refresh.status', return_value={'reserved_usd': .1, 'jobs': []}), \
                patch('refresh.threading.Thread') as thread:
            status = self.manager.start()
            self.assertEqual(status['refresh_readiness']['code'], 'exhausted')
            thread.assert_not_called()

    def test_reserved_active_free_run_can_be_collected_without_new_allowance(self):
        self.manager.configure({'provider_kind': 'apify', 'api_key': KEY,
                                'apify_free_plan_verified': True})
        with patch('apify_refresh.status', return_value={'reserved_usd': .1, 'jobs': [{'state': 'running'}]}):
            self.assertTrue(self.manager.provider_status()['refresh_readiness']['can_refresh'])

    def test_unverified_free_connection_is_not_ready(self):
        self.manager.configure({'provider_kind': 'apify', 'api_key': KEY})
        with patch('refresh.threading.Thread') as thread:
            self.assertEqual(self.manager.start()['refresh_readiness']['code'], 'unverified')
            thread.assert_not_called()

    def test_corrupt_budget_blocks_readiness_without_resetting_file(self):
        self.manager.configure({'provider_kind': 'housedata', 'api_key': KEY})
        ledger = self.manager.data / 'provider-usage.json'
        ledger.write_text('{invalid')
        with patch('refresh.threading.Thread') as thread:
            self.assertEqual(self.manager.start()['refresh_readiness']['code'], 'ledger_error')
            thread.assert_not_called()
        self.assertEqual(ledger.read_text(), '{invalid')

    def test_import_lock_disables_refresh_without_writing_status(self):
        self.manager.configure({'provider_kind': 'housedata', 'api_key': KEY})
        original = (self.manager.data / 'refresh-status.json').read_bytes()
        with self.manager.operation_lock, patch('refresh.threading.Thread') as thread:
            self.assertEqual(self.manager.provider_status()['refresh_readiness']['code'], 'busy')
            self.assertEqual(self.manager.start()['state'], 'busy')
            thread.assert_not_called()
        self.assertEqual((self.manager.data / 'refresh-status.json').read_bytes(), original)


class SavedPaidRecoveryTests(unittest.TestCase):
    """Exercise the preflight and real recovery together, with a fake provider."""
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.manager = RefreshManager(Path(self.folder.name))
        self.manager.configure({'provider_kind': 'apify', 'api_key': TOKEN})
        self.expiry = datetime.now(timezone.utc) + timedelta(hours=1)
        cfg = self.manager.config()
        cfg.pop('api_key', None)
        cfg.update(apify_api_buffer_usd=.25,
                   apify_paid_allowance=paid_allowance(expires_at=self.expiry.isoformat(), usage_budget_usd=.33))
        atomic_json(self.manager.config_path, cfg, private=True)
        self.factory = FakeFactory()

    def run_saved(self, manager=None, cfg=None):
        return self.original_run(manager or self.manager, cfg or self.manager.config(),
                                 client_factory=self.factory,
                                 normalize=lambda items, **kwargs: {'sales': items},
                                 input_builder=lambda locations, **kwargs: {'locations': locations},
                                 as_of=TODAY)

    original_run = staticmethod(apify_refresh.run_refresh)

    def state(self):
        return json.loads((self.manager.data / 'apify-state.json').read_text())

    def start_saved(self):
        class InlineWorker:
            def __init__(self, *, target, args, **kwargs):
                self.target, self.args = target, args

            def start(self):
                self.target(*self.args)

        # Exercise the real start gate and worker cleanup deterministically.
        with patch('refresh.threading.Thread', InlineWorker), \
                patch('apify_refresh.run_refresh', side_effect=self.run_saved):
            return self.manager.start()

    def expired_clock(self):
        expired_at = self.expiry + timedelta(seconds=1)

        class ExpiredClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return expired_at

        return ExpiredClock

    def stage_unpublished_county(self):
        with patch('apify_refresh._publish', side_effect=SystemExit('simulated crash before publication')):
            with self.assertRaises(SystemExit):
                self.run_saved()

    def test_expired_partial_publication_preserves_grant_and_every_job_without_provider_calls(self):
        self.stage_unpublished_county()
        before = self.state()
        config = self.manager.config_path.read_bytes()
        requests = list(self.factory.options)
        with patch('refresh.datetime', self.expired_clock()), patch('apify_refresh.datetime', self.expired_clock()):
            ready = self.manager.provider_status()['refresh_readiness']
            self.assertEqual(ready['code'], 'publication_pending')
            self.assertTrue(ready['can_refresh'])
            self.assertFalse(ready['network_required'])
            status = self.start_saved()
            self.assertEqual(status['state'], 'partial')
            self.assertEqual(status['refresh_readiness']['code'], 'expired')
            self.assertFalse(status['refresh_readiness']['can_refresh'])
        after = self.state()
        for field in ('reservations', 'paid_allowance'):
            self.assertEqual(after[field], before[field])
        self.assertEqual(after['generation']['id'], before['generation']['id'])
        self.assertEqual(after['generation']['jobs'], before['generation']['jobs'])
        self.assertEqual(self.manager.config_path.read_bytes(), config)
        self.assertEqual(self.factory.options, requests)
        self.assertEqual(self.factory.starts, ['run1'])
        snapshot = json.loads((self.manager.data / 'sales.json').read_text())
        self.assertEqual(len(snapshot['sales']), 1)
        self.assertFalse(snapshot['coverage']['complete'])
        self.assertFalse(self.manager.operation_lock.locked())

    def test_expired_partial_empty_results_are_checked_once(self):
        self.factory.items = []
        self.stage_unpublished_county()
        with patch('refresh.datetime', self.expired_clock()), patch('apify_refresh.datetime', self.expired_clock()):
            self.assertEqual(self.manager.provider_status()['refresh_readiness']['code'], 'publication_pending')
            status = self.start_saved()
            self.assertEqual(status['refresh_readiness']['code'], 'expired')
            self.assertEqual(self.state()['generation']['publication_checked_run_ids'], ['run1'])
        self.assertEqual(len(self.factory.options), 1)

    def test_expired_partial_recovery_rejects_disabled_or_replaced_grants(self):
        self.stage_unpublished_county()
        original = self.manager.config()
        for changes in ({'enabled': False}, {'id': 'replacement-grant'}):
            cfg = dict(original, apify_paid_allowance=dict(original['apify_paid_allowance'], **changes))
            atomic_json(self.manager.config_path, cfg, private=True)
            with patch('refresh.datetime', self.expired_clock()), patch('refresh.threading.Thread') as thread:
                self.assertFalse(self.manager.start()['refresh_readiness']['can_refresh'])
                thread.assert_not_called()
        self.assertFalse((self.manager.data / 'sales.json').exists())
        self.assertEqual(len(self.factory.options), 1)

    def test_existing_publication_is_not_offered_again_after_checkpoint_write_interruption(self):
        self.run_saved()
        state = self.state()
        state['generation'].pop('publication_checked_run_ids')
        atomic_json(self.manager.data / 'apify-state.json', state, private=True)
        with patch('refresh.datetime', self.expired_clock()), patch('refresh.threading.Thread') as thread:
            self.assertEqual(self.manager.start()['refresh_readiness']['code'], 'expired')
            thread.assert_not_called()

    def test_known_uncertain_recovery_reconciles_with_no_second_start_or_recovery(self):
        self.factory.wait_failures = ['run_timed_out']
        self.factory.fail_at = 'resurrect'
        self.assertEqual(self.run_saved()['state'], 'error')
        before = self.state()
        self.assertEqual(before['generation']['jobs'][0]['timeout_recovery']['phase'], 'intent')
        self.factory.fail_at = None
        ready = self.manager.provider_status()['refresh_readiness']
        self.assertEqual(ready['code'], 'reconciliation_pending')
        self.assertTrue(ready['can_refresh'])
        self.assertTrue(ready['network_required'])
        self.assertEqual(self.start_saved()['state'], 'success')
        after = self.state()
        self.assertEqual(after['reservations'], before['reservations'])
        self.assertEqual(after['paid_allowance'], before['paid_allowance'])
        self.assertEqual(self.factory.starts, ['run1'])
        self.assertEqual(len(self.factory.recoveries), 1)
        self.assertEqual(self.factory.gets, ['run1', 'run1'])
        self.assertEqual(after['generation']['jobs'][0]['timeout_recovery']['phase'], 'confirmed')

    def test_unknown_start_stays_blocked_without_provider_calls(self):
        self.factory.fail_at = 'start'
        self.assertEqual(self.run_saved()['state'], 'error')
        before = self.state()
        self.assertNotIn('run_id', before['generation']['jobs'][0])
        with patch('refresh.threading.Thread') as thread:
            self.assertEqual(self.manager.start()['refresh_readiness']['code'], 'paused')
            thread.assert_not_called()
        self.assertEqual(self.state(), before)
        self.assertEqual(len(self.factory.options), 1)

    def test_exhausted_free_allowance_publishes_saved_partial_county_offline(self):
        cfg = self.manager.config()
        cfg.pop('apify_paid_allowance')
        cfg.update(apify_free_plan_verified=True, apify_api_buffer_usd=.02, apify_credit_budget_usd=.10)
        atomic_json(self.manager.config_path, cfg, private=True)
        self.stage_unpublished_county()
        before = self.state()
        ready = self.manager.provider_status()['refresh_readiness']
        self.assertEqual(ready['code'], 'publication_pending')
        self.assertFalse(ready['network_required'])
        status = self.start_saved()
        self.assertEqual(status['state'], 'success')
        self.assertEqual(status['refresh_readiness']['code'], 'exhausted')
        self.assertEqual(self.state()['reservations'], before['reservations'])
        self.assertEqual(self.state()['generation']['id'], before['generation']['id'])
        self.assertEqual(self.state()['generation']['jobs'], before['generation']['jobs'])
        self.assertEqual(len(self.factory.options), 1)
        self.assertTrue((self.manager.data / 'sales.json').exists())

    def test_exhausted_free_publication_requires_unchanged_generation_criteria(self):
        cfg = self.manager.config()
        cfg.pop('apify_paid_allowance')
        cfg.update(apify_free_plan_verified=True, apify_api_buffer_usd=.02, apify_credit_budget_usd=.10)
        atomic_json(self.manager.config_path, cfg, private=True)
        self.stage_unpublished_county()
        cfg['apify_max_items_per_county'] = 5000
        atomic_json(self.manager.config_path, cfg, private=True)
        before = self.state()
        with patch('refresh.threading.Thread') as thread:
            self.assertEqual(self.manager.start()['refresh_readiness']['code'], 'exhausted')
            thread.assert_not_called()
        self.assertEqual(self.state(), before)


if __name__ == '__main__':
    unittest.main()
