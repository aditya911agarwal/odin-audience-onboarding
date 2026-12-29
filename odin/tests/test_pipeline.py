import sys, os, types, unittest, tempfile, subprocess, io, contextlib, importlib, json
from unittest.mock import MagicMock, patch
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / d) for d in ['shared', 'facebook', 'google-ads', 'decryption']]
os.environ.update(GCS_BUCKET_NAME='fake', GOOGLE_CONSENT='CONSENT_GRANTED', GOOGLE_ACCOUNTS='{"1":"9","2":"9"}', META_ACCOUNTS='["3"]')
for name in ['google', 'google.cloud', 'google.api_core', 'google.api_core.exceptions', 'google.oauth2', 'google.oauth2.service_account', 'google.auth', 'google.auth.transport', 'google.auth.transport.requests', 'flask', 'requests']:
    sys.modules[name] = MagicMock()
import engine as e, core as c, odin_gads_upload as ga, odin_facebook_upload as fb, odin_decryption as dec
from transport import Client

class Blob:

    def __init__(self, b, n):
        self.b, self.name = (b, n)

    def open(self, m, **kw):
        f = io.BytesIO(self.b.data.get(self.name, b''))
        if m == 'wb':
            old = f.close

            def close():
                if not f.closed:
                    self.b.data[self.name] = f.getvalue()
                old()
            f.close = close
        return f

class Bucket:

    def __init__(self):
        self.data = {}

    def blob(self, n, **kw):
        return Blob(self, n)

class Pipeline(unittest.TestCase):

    def test_outdated_prefix_belongs_to_discovery(self):
        with patch.dict(os.environ, GCS_OUTDATED_PREFIX='processed/sub/', GCS_PROCESSED_PREFIX='processed/'):
            with self.assertRaisesRegex(ValueError, 'overlapping'):
                e.validate_storage_prefixes('decrypt')
            for service in ('GMP', 'META'):
                e.validate_storage_prefixes(service)

    def test_all_services_check_shared_storage_paths(self):
        with patch.dict(os.environ, GCS_ERROR_PREFIX='staging/', GCS_STAGING_PREFIX='staging/'):
            for service in ('decrypt', 'GMP', 'META'):
                with self.assertRaisesRegex(ValueError, 'overlapping'):
                    e.validate_storage_prefixes(service)

    def setUp(self):
        sys.modules["requests"].Session.side_effect = MagicMock
        import store
        store.reset_event_context()
        self.ready = patch('store.bq.insert_rows_json', return_value=[])
        self.ready.start()
        self.addCleanup(self.ready.stop)
        self.env = patch.dict(os.environ, BQ_DATASET_ID='test')
        self.env.start()
        self.addCleanup(self.env.stop)
        self.j = dict(c.parse_snapshot_filename('EMAIL_A_B_GMP_20261221_125945.csv.gpg'), uid='x', execution='e', accounts={'1': '9', '2': '9'}, count=3, current='new', phase='plan')
        self.s = {'base': {a: dict(archive='old', full=e.time.time()) for a in self.j['accounts']}}
        self.b = Bucket()
        self.b.data = {'old': b'a\nb\nc\nd\n', 'new': b'a\nc\nd\n'}
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        for mod in (e, ga, fb):
            self.stack.enter_context(patch.object(mod, 'bucket', self.b))

    def test_filename_parsing_and_traversal(self):
        self.assertEqual(self.j['name'], 'A_B')
        self.assertNotEqual(c.parse_snapshot_filename(self.j['file'].replace('EMAIL', 'PHONENUMBER'))['stream'], self.j['stream'])
        with self.assertRaises(c.Stop):
            c.parse_snapshot_filename('../' + self.j['file'])

    def test_hash_validation_and_deduplication(self):
        v = b'A' * 64
        rows, n, bad = c.validate_and_deduplicate_rows([v, v.lower()], 'EMAIL')
        self.assertEqual(list(rows), [v.lower()])
        with self.assertRaises(c.Stop):
            c.validate_and_deduplicate_rows([b'bad'], 'EMAIL')
        with self.assertRaises(c.Stop):
            c.validate_and_deduplicate_rows([], 'EMAIL')

    def test_excessive_removal_hold(self):
        self.b.data['new'] = b'w\nx\ny\nz\n'
        with self.assertRaisesRegex(c.Stop, 'removal_hold'):
            e.build_upload_plans(self.j, self.s)

    def test_accounts_share_a_delta(self):
        e.build_upload_plans(self.j, self.s)
        self.assertEqual(len(self.j['plans']), 1)
        op, path, n = self.j['plans'][0]['ops'][0]
        self.assertEqual((op, n, self.b.data[path]), ('REMOVE', 1, b'b\n'))

    def test_new_and_existing_accounts(self):
        del self.s['base']['2']
        e.build_upload_plans(self.j, self.s)
        self.assertEqual([p['mode'] for p in self.j['plans']], ['DELTA', 'FULL'])

    def test_annual_refresh_removes_missing_ids(self):
        for b in self.s['base'].values():
            b['full'] = 0
        e.build_upload_plans(self.j, self.s)
        self.assertEqual([v[0] for v in self.j['plans'][0]['ops']], ['ADD', 'REMOVE'])

    def test_google_consent_only_on_add(self):
        self.j['ids'] = {'1': 'a/5', '2': 'a/6'}
        body = ga.build_google_batch(self.j, ['1', '2'], 'REMOVE', ['a'])
        self.assertNotIn('consent', body)
        self.assertEqual(len(body['destinations']), 2)
        self.assertIn('consent', ga.build_google_batch(self.j, ['1'], 'ADD', ['a']))

    def test_google_partial(self):
        api = MagicMock()
        api.send_request.return_value = {'requestStatusPerDestination': [{'requestStatus': 'SUCCESS'}, {'requestStatus': 'PARTIAL_SUCCESS'}]}
        group = dict(accounts=['1', '2'], requests=[dict(check=0, id='r', op='ADD', seq=1)])
        self.j['done'] = []
        with patch.object(ga, 'commit_account_snapshot') as ok, patch.object(ga, 'record_chunk_event'):
            delay = ga.check_google_request_status(api, self.j, self.s, dict(mode='FULL'), group, lambda: None, float('inf'))
            self.assertEqual(ok.call_args.args[2], '1')
            self.assertEqual(group['accounts'], ['2'])
            self.assertTrue(delay)

    def test_meta_final_batch_flag(self):
        api = MagicMock()
        api.send_request.return_value = {'num_invalid_entries': 0}
        api.next = 0
        with patch.object(fb, 'resolve_audience_id', return_value='7'), patch.object(fb, 'is_meta_audience_ready', return_value=True), patch.object(fb, 'record_chunk_event'), patch.dict(os.environ, BATCH_SIZE='2'):
            fb.replace_meta_audience(api, self.j, self.s, {}, '1', lambda: None, float('inf'))
            seq = [call.args[2]['session'] for call in api.send_request.call_args_list]
            self.assertEqual([v['last_batch_flag'] for v in seq], [False, True])
            self.assertEqual(seq[0]['session_id'], seq[1]['session_id'])

    def test_unknown_existing_meta(self):
        self.j.update(ids={}, platform='META')
        with patch.object(e, 'lookup_or_register_audience', return_value='7'), self.assertRaisesRegex(c.Stop, 'missing_meta_baseline'):
            e.resolve_audience_id(self.j, {'base': {}}, '1', lambda: None, lambda: None)

    def test_new_meta(self):
        self.j.update(ids={}, platform='META')
        with patch.object(e, 'lookup_or_register_audience', return_value=None), patch.object(e, 'record_account_status'):
            self.assertEqual(e.resolve_audience_id(self.j, {'base': {}}, '1', lambda: None, lambda: '007'), '007')

    def test_uncertain(self):

        def simulate_uncertain_write():
            raise c.Stop('uncertain')
        with self.assertRaises(c.Stop):
            e.submit_with_checkpoint(self.j, lambda: None, simulate_uncertain_write)
        self.assertTrue(self.j['sending'])

    def test_retries(self):
        self.assertEqual(c.calculate_retry_delay('rate', 0, 0, 120), 120)
        self.assertEqual(c.calculate_retry_delay('server', 8, 0), 0)
        self.assertEqual(c.calculate_retry_delay('invalid_data', 0, 0), 0)
        self.assertGreater(c.calculate_retry_delay('quota', 0, 0), 0)

    def test_token_refresh_limit(self):
        api = Client('https://example.invalid', MagicMock(return_value='x'), 100000)
        r = MagicMock(status_code=401)
        r.json.return_value = {'error': {'code': 190}}
        api.http.request.return_value = r
        with self.assertRaisesRegex(c.Stop, 'auth'):
            api.send_request('POST', 'usersreplace')
        self.assertEqual(api.http.request.call_count, 2)

    def test_full_state_machine(self):
        import copy
        store = {'active': dict(self.j, phase='prepare', generation='1', crc='fake', created=1), 'base': {}}
        body = dict(stream=self.j['stream'], uid='x', run='new')

        def save_test_checkpoint(path, data, gen):
            store.clear()
            store.update(copy.deepcopy(data))
            return gen + 1

        def simulate_upload(j, s, save_test_checkpoint, end):
            self.assertEqual(j['plans'][0]['mode'], 'FULL')
            j['done'] = list(j['accounts'])
            return 0

        def archive_completed_snapshot(j, s):
            s.pop('active')
        for k, v in dict(acquire_lease=lambda *a: contextlib.nullcontext(), read_checkpoint=lambda path: (copy.deepcopy(store), 1), write_checkpoint=save_test_checkpoint, write_normalized_snapshot=lambda *a: 3, recover_legacy_baselines=lambda *a: None, archive_completed_snapshot=archive_completed_snapshot, delete_attempt_files=lambda *a: None).items():
            self.stack.enter_context(patch.object(e, k, v))
        self.stack.enter_context(patch.object(Blob, 'exists', lambda b: False, create=True))
        self.assertEqual(e.advance_snapshot_job(body, 'decrypt', lambda *args: None)['phase'], 'plan')
        self.assertEqual(e.advance_snapshot_job(body, 'GMP', simulate_upload)['phase'], 'done')
        self.assertNotIn('active', store)

    def test_headerless_batches(self):
        self.assertEqual(list(e.read_batches_from_offset('new', 2, 0)), [(['a', 'c'], 4), (['d'], 6)])
        self.assertEqual(list(e.read_batches_from_offset('new', 2, 4)), [(['d'], 6)])

    def test_google_pending(self):
        api = MagicMock()
        api.send_request.return_value = {'requestStatusPerDestination': [{'requestStatus': 'PROCESSING'}]}
        group = dict(accounts=['1'], requests=[dict(check=0, id='r', op='ADD', seq=1, sent=e.time.time())])
        self.assertGreater(ga.check_google_request_status(api, self.j, self.s, {}, group, lambda: None, float('inf')), 0)
        self.assertNotIn('states', group['requests'][0])

    def test_session_expired(self):
        self.j['sessions'] = {'1': dict(id=1, start=0, seq=0, count=0, offset=0, size=2)}
        with patch.object(fb, 'resolve_audience_id', return_value='7'), self.assertRaisesRegex(c.Stop, 'session_expired'):
            fb.replace_meta_audience(MagicMock(), self.j, self.s, {}, '1', lambda: None, float('inf'))

    def test_rate_then_resume(self):
        import copy, store
        self.j.update(phase='upload', done=[], attempts=0)
        db = {e.root + 'streams/' + self.j['stream']: {'active': self.j, 'base': {}}}
        body = dict(stream=self.j['stream'], uid='x', run='execution1')

        def save_test_checkpoint(path, data, gen):
            db[path] = copy.deepcopy(data)
            return gen + 1

        def simulate_retry(j, s, save_test_checkpoint, end):
            if not j['attempts']:
                raise c.Stop('rate', 90)
            j['done'] = list(j['accounts'])
            return 0
        for k, v in dict(acquire_lease=lambda *a: contextlib.nullcontext(), read_checkpoint=lambda path: (copy.deepcopy(db.get(path, {})), 1), write_checkpoint=save_test_checkpoint, archive_completed_snapshot=lambda j, s: s.pop('active'), delete_attempt_files=lambda *a: None).items():
            self.stack.enter_context(patch.object(e, k, v))
        self.stack.enter_context(patch.object(Blob, 'exists', lambda b: False, create=True))
        with patch('time.time', return_value=150000):
            r = e.advance_snapshot_job(body, 'GMP', simulate_retry)
            self.assertEqual((r['delay'], r['failed']), (90, False))
            self.assertEqual(e.advance_snapshot_job(body, 'GMP', simulate_retry)['delay'], 91)
        with patch('time.time', return_value=150092):
            self.assertEqual(e.advance_snapshot_job(body, 'GMP', simulate_retry)['phase'], 'done')
        rows = [call.args[1][0] for call in store.bq.insert_rows_json.call_args_list]
        self.assertEqual([r['event'] for r in rows], ['retry_pending', 'retry_resumed', 'completed'])
        self.assertTrue(all((r['severity'] == 'INFO' for r in rows)))

    def test_verify_before_delete(self):
        import store
        src = MagicMock(generation=10, size=111, crc32c='valid')
        with patch.object(store, 'bucket') as b:
            out = b.blob.return_value
            out.rewrite.return_value = (None, 111, 111)
            out.size = 111
            out.crc32c = 'wrong'
            with self.assertRaisesRegex(c.Stop, 'transfer_conflict'):
                store.copy_verify_and_optionally_delete(src, 'dst')
            src.bucket.blob.return_value.delete.assert_not_called()
            out.crc32c = 'valid'
            store.copy_verify_and_optionally_delete(src, 'dst')
            src.bucket.blob.return_value.delete.assert_called_once_with(if_generation_match=10)

    def test_rate_hints(self):
        for code, data, headers, expected in [(429, {}, {'Retry-After': '305'}, 305), (400, {'error': {'code': 80003}}, {'X-Business-Use-Case-Usage': '{"a":[{"estimated_time_to_regain_access":7}]}'}, 420)]:
            api = Client('https://example.invalid', lambda force: 'token', 240)
            api.http.request.return_value = MagicMock(status_code=code, headers=headers)
            api.http.request.return_value.json.return_value = data
            with self.assertRaises(c.Stop) as caught:
                api.send_request('POST', 'upload')
            self.assertEqual((caught.exception.reason, caught.exception.wait), ('rate', expected))

    def test_bounded_exponential(self):
        with patch('core.random.randint', return_value=0):
            self.assertEqual([c.calculate_retry_delay('rate', n, 0) for n in (0, 1, 2, 3, 4, 5, 6, 13, 14)], [60, 120, 240, 480, 960, 1800, 1800, 1800, 0])

    def test_reset_pacific(self):
        import datetime
        now = datetime.datetime(2026, 12, 2, 7, 50, tzinfo=datetime.timezone.utc).timestamp()
        self.assertEqual(c.calculate_retry_delay('quota', 0, now), 720)

    def test_no_payload_in_logs(self):
        import store
        capture = io.StringIO()
        with contextlib.redirect_stdout(capture), patch.object(store.bq, 'insert_rows_json', side_effect=RuntimeError('private_payload')):
            store.update_event_context(routes={'GMP': {'account': 'private_payload'}})
            store.record_pipeline_event('retry_pending', 'INFO', 'rate', 60)
        self.assertNotIn('private_payload', capture.getvalue())
        self.assertIn('event_sink_failed', capture.getvalue())

    def test_routes_via_secret(self):
        with patch.dict(os.environ, ACCOUNTS_SECRET='name'), patch('store.read_secret', return_value=b'{"GMP":{"11":"22"},"META":["33"]}') as load:
            self.assertEqual(c.get_platform_accounts('GMP'), {'11': '22'})
            self.assertEqual(c.get_platform_accounts('META'), {'33': ''})
            load.assert_called_once()

    @unittest.skipIf(os.getenv('SKIP_GPG') == '1', 'host blocks gpg-agent socket')
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as home:

            def run_test_gpg(*args, data=b''):
                return subprocess.run(['gpg', '--homedir', home, '--batch', '--pinentry-mode', 'loopback', '--passphrase', 'test', *args], input=data, stdout=subprocess.PIPE, check=True).stdout
            run_test_gpg('--quick-generate-key', 'Offline <test@example.invalid>', 'rsa2048', 'encrypt', '1d')
            priv = run_test_gpg('--export-secret-keys')
            raw = b'c' * 64 + b'\n'
            cipher = run_test_gpg('--trust-model', 'always', '-r', 'test@example.invalid', '--encrypt', data=raw)
            src = MagicMock()
            src.download_to_filename.side_effect = lambda p, **kw: Path(p).write_bytes(cipher)
            with patch.object(dec, 'read_secret', side_effect=[priv, b'test']), patch.object(dec, 'bucket') as b:
                b.blob.return_value.upload_from_filename.side_effect = lambda p, **kw: self.assertEqual(Path(p).read_bytes(), raw)
                dec.decrypt_snapshot(src, 'raw')
                b.blob.return_value.upload_from_filename.assert_called_once()
            subprocess.run(['gpgconf', '--homedir', home, '--kill', 'gpg-agent'])
if __name__ == '__main__':
    unittest.main()
