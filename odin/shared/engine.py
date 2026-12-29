import time, uuid, datetime as dt, os
from core import *
from store import *
from flask import Flask, request

def discover_and_queue_snapshots(execution):
    minutes = int(get_setting('STALE_IN_PROGRESS_MINUTES', '60'))
    if minutes < 35:
        raise Stop('unsafe_stale_interval')
    run_bigquery_sql(f"UPDATE {get_table_reference('status')} AS st SET status='failed',updated_at=CURRENT_TIMESTAMP()\n        WHERE status='in_progress' AND execution_id IS NULL AND\n        COALESCE(updated_at,(SELECT MAX(ts) FROM {get_table_reference('log')} AS l\n          WHERE l.filename=st.filename),TIMESTAMP '1970-01-01 00:00:00 UTC')\n          < TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {minutes} MINUTE)")
    if not 0 <= float(get_setting('MAX_INVALID_PCT', '5')) <= 100:
        raise Stop('threshold_config')
    source = os.getenv('SOURCE_BUCKET', '')
    sp = os.getenv('SOURCE_PREFIX', '')
    failed = False
    if source:
        if source == bucket.name:
            raise Stop('source_equals_work')
        for obj in g.list_blobs(source, prefix=sp):
            f = obj.name[len(sp):]
            if not f.endswith('.gpg'):
                continue
            try:
                update_event_context(filename=None, platform=None, stream=build_state_key(obj.name), phase='transfer')
                info = parse_snapshot_filename(f)
                if not get_platform_accounts(info['platform']):
                    continue
                receipt = root + 'receipts/' + build_state_key(source, obj.name, str(obj.generation))
                update_event_context(stream=info['stream'], filename=f, platform=info['platform'], phase='transfer')
                if bucket.blob(receipt).exists():
                    continue
                copy_verify_and_optionally_delete(obj, get_storage_prefix('encrypted') + f, get_setting('DELETE_VERIFIED_SOURCE', 'false').lower() == 'true')
                write_checkpoint(receipt, dict(crc=obj.crc32c), 0)
                record_pipeline_event('source_moved' if get_setting('DELETE_VERIFIED_SOURCE', 'false').lower() == 'true' else 'source_copied')
            except Exception as exc:
                if is_transient_cloud_error(exc):
                    record_pipeline_event('transfer_retry', 'INFO', type(exc).__name__)
                    raise
                failed = True
                log_pipeline_message('transfer_failed', 'ERROR', execution=execution, reason=getattr(exc, 'reason', type(exc).__name__), object_key=build_state_key(obj.name))
    groups = {}
    for obj in bucket.list_blobs(prefix=get_storage_prefix('encrypted')):
        f = obj.name[len(get_storage_prefix('encrypted')):]
        if not f.endswith('.gpg'):
            continue
        try:
            info = parse_snapshot_filename(f)
            groups.setdefault(info['stream'], []).append((info['stamp'], f, obj))
        except Stop:
            log_pipeline_message('invalid_filename', 'ERROR', object_key=build_state_key(f))
            failed = True
    for obj in bucket.list_blobs(prefix=root + 'streams/'):
        groups.setdefault(obj.name.split('/')[-1], [])
    jobs = []
    for sid, items in groups.items():
        try:
            update_event_context(stream=sid, filename=None, platform=None, phase='discovery')
            with acquire_lease(sid, 400):
                path = root + 'streams/' + sid
                s, gen = read_checkpoint(path)
                j = s.get('active')
                if j and items and (max((i[0] for i in items)) > j['stamp']) and (j['phase'] in ('prepare', 'plan')) and ('archive' not in j):
                    move_storage_object(bucket.blob(get_storage_prefix('encrypted') + j['file']), get_storage_prefix('outdated') + j['file'])
                    for a in j['accounts']:
                        record_account_status(j, a, 'outdated')
                    s.pop('active')
                    for a in list(s.get('base', {})):
                        if s['base'][a].get('legacy'):
                            del s['base'][a]
                    s.pop('history_checked', None)
                    gen = write_checkpoint(path, s, gen)
                    delete_attempt_files(j, s)
                    j = None
                if j:
                    if any((b.get('full') and time.time() - b['full'] > int(get_setting('REFRESH_ALERT_DAYS', '500')) * 86400 for b in s.get('base', {}).values())):
                        log_pipeline_message('refresh_overdue', 'ERROR', stream=sid)
                    if time.time() - j.get('heartbeat', j['created']) > minutes * 60 and j.get('due', 0) < time.time():
                        log_pipeline_message('recovering_stale_checkpoint', 'WARNING', stream=sid)
                    if j.get('blocked'):
                        log_pipeline_message('reconciliation_required', 'ERROR', stream=sid, reason=j['blocked'])
                        failed = True
                        continue
                    if j.get('retry_run') != execution:
                        j.update(attempts=0, retry_run=execution)
                        write_checkpoint(path, s, gen)
                else:
                    items.sort(reverse=True, key=lambda x: x[:2])
                    info = s.get('last')
                    if items:
                        stamp, f, obj = items[0]
                        if info and stamp == info['stamp'] and (obj.crc32c != info['crc']):
                            raise Stop('corrected_snapshot_needs_review')
                        if not info or stamp > info['stamp']:
                            info = dict(parse_snapshot_filename(f), crc=obj.crc32c, generation=str(obj.generation))
                        for t, name, old in items:
                            if t < info['stamp']:
                                move_storage_object(old, get_storage_prefix('outdated') + name)
                                outdated = dict(parse_snapshot_filename(name), execution=execution)
                                record_pipeline_event('outdated', filename=name, platform=info['platform'])
                                for a in get_platform_accounts(info['platform']):
                                    record_account_status(outdated, a, 'outdated')
                            elif 'archive' in info and name == info['file']:
                                move_storage_object(old, get_storage_prefix('processed') + 'encrypted/' + name)
                    if not info:
                        continue
                    accts = get_platform_accounts(info['platform'])
                    if not accts:
                        continue
                    base = s.setdefault('base', {})
                    if 'archive' in info:
                        if info['platform'] == 'GMP' and any((a in base and time.time() - base[a].get('full', 0) > int(get_setting('REFRESH_ALERT_DAYS', '500')) * 86400 for a in accts)):
                            log_pipeline_message('refresh_overdue', 'ERROR', stream=sid)
                        due = [a for a in accts if a not in base or base[a]['file'] != info['file'] or (info['platform'] == 'GMP' and time.time() - base[a].get('full', 0) >= int(get_setting('REFRESH_DAYS', '365')) * 86400)]
                        if not due:
                            continue
                        accts = {a: accts[a] for a in due}
                    j = dict(info, execution=execution, accounts=accts, phase='prepare', created=time.time(), retry_run=execution, uid=uuid.uuid4().hex)
                    s['active'] = j
                    write_checkpoint(path, s, gen)
                jobs.append(dict(stream=sid, platform=j['platform'], uid=j['uid']))
        except Exception as exc:
            if is_transient_cloud_error(exc):
                raise
            log_pipeline_message('planning_failure', 'ERROR', stream=sid, reason=getattr(exc, 'reason', type(exc).__name__))
            failed = True
    return dict(jobs=jobs, failed=failed)

def write_normalized_snapshot(blob, dst, kind):
    with blob.open('rb', chunk_size=4 * 1024 ** 2) as src:
        rows, total, bad = validate_and_deduplicate_rows(src, kind)
        count = 0
        with bucket.blob(dst).open('wb', chunk_size=4 * 1024 ** 2) as out:
            for row in rows:
                out.write(row + b'\n')
                count += 1
    log_pipeline_message('normalized', invalid=bad, unique=count, duplicates=total - count - bad)
    return count

def recover_legacy_baselines(j, s):
    if s.get('history_checked'):
        return
    candidates = {}
    for obj in bucket.list_blobs(prefix=get_storage_prefix('processed')):
        name = obj.name.split('/')[-1]
        if not name.endswith('.csv'):
            continue
        try:
            x = parse_snapshot_filename(name + '.gpg')
        except Stop:
            continue
        if x['stream'] == j['stream'] and x['stamp'] < j['stamp']:
            candidates.setdefault(name, []).append(obj)
    if candidates:
        rows = run_bigquery_sql(f"SELECT filename,customerid FROM {get_table_reference('status')}\n        WHERE status='completed' AND (platform IS NULL OR platform=@p)\n        AND STRPOS(filename,@n)>0", p=j['platform'], n=j['name'])
        for a in j['accounts']:
            if a in s['base']:
                continue
            valid = {os.path.basename(r.filename).removesuffix('.gpg') for r in rows if r.customerid == a}
            possible = [n for n in candidates if n in valid and len(candidates[n]) == 1]
            if possible:
                n = max(possible, key=lambda n: parse_snapshot_filename(n + '.gpg')['stamp'])
                obj = candidates[n][0]
                dst = get_storage_prefix('staging') + j['uid'] + '/legacy-' + build_state_key(obj.name)
                if not any((b.get('archive') == dst for b in s['base'].values())):
                    write_normalized_snapshot(obj, dst, j['kind'])
                if lookup_or_register_audience(j, a):
                    s['base'][a] = dict(file=n + '.gpg', archive=dst, full=0, legacy=True)
    s['history_checked'] = True

def prepare_snapshot(j, s, decrypt):
    if 'archive' not in j:
        src = bucket.blob(get_storage_prefix('encrypted') + j['file'], generation=int(j['generation']))
        raw = get_storage_prefix('decrypted') + j['uid'] + '/' + j['file'][:-4]
        if not bucket.blob(raw).exists():
            decrypt(src, raw)
        dst = get_storage_prefix('staging') + j['uid'] + '/current'
        j['count'] = write_normalized_snapshot(bucket.blob(raw), dst, j['kind'])
        j['current'] = dst
    else:
        archive = bucket.blob(j['archive'])
        archive.reload()
        if str(archive.generation) != j['archive_generation']:
            raise Stop('invalid_baseline')
        j['current'] = j['archive']
    j['phase'] = 'plan'

def build_upload_plans(j, s):
    plans = {}
    for a in j['accounts']:
        b = s['base'].get(a, {})
        prior = b.get('archive')
        if prior and b.get('generation'):
            existing = bucket.blob(prior)
            existing.reload()
            if str(existing.generation) != str(b['generation']):
                raise Stop('invalid_baseline')
        how = select_upload_mode(j['platform'], prior, (time.time() - b.get('full', 0)) / 86400)
        pid = build_state_key(prior, how)
        if pid in plans:
            plans[pid]['accounts'].append(a)
            continue
        base = get_storage_prefix('staging') + j['uid'] + '/' + pid
        plus, minus, old = (j['count'], 0, 0)
        if prior:
            with bucket.blob(prior).open('rb') as x, bucket.blob(j['current']).open('rb') as y, bucket.blob(base + '-add').open('wb') as add, bucket.blob(base + '-remove').open('wb') as remove:
                plus, minus, old = compare_sorted_snapshots(x, y, add.write, remove.write)
            log_pipeline_message('delta', stream=j['stream'], added=plus, removed=minus, previous=old)
            check_removal_threshold(minus, old)
        ops = []
        if how != 'DELTA':
            ops.append(['ADD', j['current'], j['count']])
        elif plus:
            ops.append(['ADD', base + '-add', plus])
        if b.get('legacy') and minus and (how != 'REPLACE') and (get_setting('TRUST_LEGACY_REMOVALS', 'false') != 'true'):
            log_pipeline_message('legacy_removals_held', 'WARNING', stream=j['stream'], removed=minus)
            minus = 0
        if minus and how != 'REPLACE':
            ops.append(['REMOVE', base + '-remove', minus])
        plans[pid] = dict(accounts=[a], mode=how, ops=ops)
    j.update(plans=list(plans.values()), ids={}, done=[], phase='upload')

def read_batches_from_offset(path, size, offset):
    with bucket.blob(path).open('rb', chunk_size=4 * 1024 ** 2) as src:
        src.seek(offset)
        while True:
            lines = list(itertools.islice(src, size))
            if not lines:
                return
            offset += sum(map(len, lines))
            yield ([x.strip().decode('ascii') for x in lines], offset)

def commit_account_snapshot(j, s, a, how, save_job_progress):
    old = s['base'].get(a, {})
    archive = get_storage_prefix('processed') + j['file'][:-4]
    if not j.get('published'):
        if j['current'] != archive:
            src = bucket.blob(j['current'])
            src.reload()
            copy_verify_and_optionally_delete(src, archive, False)
        check = bucket.blob(archive)
        check.reload()
        j['archive_generation'] = str(check.generation)
        j['published'] = True
        save_job_progress()
    record_account_status(j, a, 'completed')
    record_pipeline_event('account_completed', accounts=a, operation=how)
    s['base'][a] = dict(file=j['file'], archive=archive, generation=j['archive_generation'], count=j['count'], full=time.time() if how == 'FULL' else old.get('full', 0), audience=j['ids'][a])
    j['done'].append(a)
    save_job_progress()

def archive_completed_snapshot(j, s):
    if 'archive' not in j:
        enc = bucket.blob(get_storage_prefix('encrypted') + j['file'])
        if enc.exists():
            enc.reload()
            if str(enc.generation) != j['generation']:
                raise Stop('generation_changed')
            move_storage_object(enc, get_storage_prefix('processed') + 'encrypted/' + j['file'])
        raw = bucket.blob(get_storage_prefix('decrypted') + j['uid'] + '/' + j['file'][:-4])
        if raw.exists():
            raw.reload()
            raw.delete(if_generation_match=raw.generation)
    s['last'] = {k: j[k] for k in ('file', 'kind', 'name', 'platform', 'stamp', 'stream', 'count', 'crc')}
    s['last']['archive'] = get_storage_prefix('processed') + j['file'][:-4]
    s['last']['archive_generation'] = j['archive_generation']
    s.pop('active')

def delete_attempt_files(j, s):
    for raw in bucket.list_blobs(prefix=get_storage_prefix('decrypted') + j['uid'] + '/'):
        raw.delete(if_generation_match=raw.generation)
    for x in bucket.list_blobs(prefix=get_storage_prefix('staging') + j['uid'] + '/'):
        if not any((v.get('archive') == x.name for v in s['base'].values())):
            x.delete(if_generation_match=x.generation)

def build_workflow_response(j, delay=0, failed=False):
    return dict(phase=j.get('phase', 'done'), platform=j.get('platform', ''), delay=delay, failed=failed)

def advance_snapshot_job(body, service, worker):
    sid = body['stream']
    if not re.fullmatch('[a-f0-9]{64}', sid):
        raise Stop('invalid_stream')
    path = root + 'streams/' + sid
    with acquire_lease(sid, 400 if service == 'decrypt' else 1950):
        s, gen = read_checkpoint(path)
        j = s.get('active')
        if not j:
            return build_workflow_response({})
        update_event_context(stream=sid, filename=j['file'], platform=j['platform'], phase=j['phase'], accounts=','.join((a for a in j['accounts'] if a not in j.get('done', []))))
        j['execution'] = body['run']
        if not re.fullmatch('[a-zA-Z0-9_-]+', body.get('run', '')):
            raise Stop('invalid_execution')
        if any((get_platform_accounts(j['platform']).get(a) != login for a, login in j['accounts'].items())):
            raise Stop('destination_changed')
        if j['uid'] != body['uid']:
            raise Stop('stale_execution')

        def save_job_progress():
            nonlocal gen
            j['heartbeat'] = time.time()
            gen = write_checkpoint(path, s, gen)
        if j.get('blocked'):
            record_pipeline_event('held', 'ERROR', j['blocked'])
            return build_workflow_response(j, failed=True)
        if j.get('due', 0) > time.time():
            return build_workflow_response(j, int(j['due'] - time.time()) + 1)
        expected = 'decrypt' if j['phase'] == 'prepare' else j['platform']
        if service != expected:
            return build_workflow_response(j)
        if service != 'decrypt' and bucket.blob(root + 'circuit/' + service + '/' + body['run']).exists():
            record_pipeline_event('platform_paused', 'WARNING', 'auth_or_permission')
            return build_workflow_response(j, failed=True)
        if service != 'decrypt':
            quota, _ = read_checkpoint(root + 'quota/' + service)
            if quota.get('until', 0) > time.time():
                pause = int(quota['until'] - time.time()) + 1
                record_pipeline_event('quota_wait', 'INFO', 'shared_cooldown', pause)
                return build_workflow_response(j, pause)
        try:
            if j.pop('retry_reason', None):
                record_pipeline_event('retry_resumed', attempt=j.get('attempts', 0))
            if service == 'decrypt':
                prepare_snapshot(j, s, worker)
                record_pipeline_event('prepared')
            else:
                if not 0 <= float(get_setting('MAX_REMOVAL_PCT', '30')) <= 100 or not 0 <= float(get_setting('MAX_INVALID_PCT', '5')) <= 100:
                    raise Stop('threshold_config')
                end = time.monotonic() + int(get_setting('SLICE_SECONDS', '1100'))
                if j['phase'] == 'plan':
                    recover_legacy_baselines(j, s)
                    save_job_progress()
                    build_upload_plans(j, s)
                    save_job_progress()
                if j['phase'] == 'upload':
                    if time.monotonic() > end:
                        return build_workflow_response(j, 1)
                    wait = worker(j, s, save_job_progress, end)
                    if wait:
                        j.update(due=time.time() + wait, attempts=0)
                        save_job_progress()
                        return build_workflow_response(j, wait)
                    if set(j['done']) != set(j['accounts']):
                        raise Stop('incomplete')
                    j['phase'] = 'archive'
                    save_job_progress()
                if j['phase'] == 'archive':
                    archive_completed_snapshot(j, s)
                    save_job_progress()
                    record_pipeline_event('completed', phase='archive', accounts=','.join(j['accounts']))
                    try:
                        delete_attempt_files(j, s)
                    except Exception:
                        log_pipeline_message('cleanup_failed', 'WARNING', stream=sid)
                    return build_workflow_response({})
            j.update(attempts=0, due=0)
            save_job_progress()
            return build_workflow_response(j)
        except Stop as e:
            delay = calculate_retry_delay(e.reason, j.get('attempts', 0), time.time(), e.wait)
            if e.reason == 'busy':
                return build_workflow_response(j, e.wait)
            if e.reason in ('quota', 'rate') and delay:
                cooldown = root + 'quota/' + service
                previous, v = read_checkpoint(cooldown)
                try:
                    write_checkpoint(cooldown, dict(until=max(previous.get('until', 0), time.time() + delay)), v)
                except PreconditionFailed:
                    pass
            if e.reason in ('auth', 'permission'):
                write_checkpoint(root + 'circuit/' + j['platform'] + '/' + body['run'], {'reason': e.reason}, 0)
            if delay and (e.reason != 'quota' or j.get('attempts', 0) < 2):
                j.update(due=time.time() + delay, attempts=j.get('attempts', 0) + int(e.reason != 'busy'))
                j['retry_reason'] = e.reason
                save_job_progress()
                record_pipeline_event('quota_wait' if e.reason == 'quota' else 'retry_pending', 'INFO', e.reason, delay, j['attempts'])
                return build_workflow_response(j, delay)
            if j['platform'] == 'GMP' and any((p['mode'] == 'FULL' for p in j.get('plans', []))):
                log_pipeline_message('full_refresh_failed', 'ERROR', stream=sid)
            record_pipeline_event('retry_exhausted' if e.reason in ('quota', 'server', 'rate') else 'upload_failed', 'ERROR', e.reason, attempt=j.get('attempts', 0))
            if e.reason in ('invalid_data', 'decrypt_failed', 'removal_hold') and 'archive' not in j:
                original = bucket.blob(get_storage_prefix('encrypted') + j['file'])
                dest = get_storage_prefix('error') + j['uid'] + '/' + j['file']
                if original.exists():
                    original.reload()
                    if str(original.generation) != j['generation']:
                        raise Stop('generation_changed')
                    move_storage_object(original, dest)
                else:
                    quarantine = bucket.blob(dest)
                    quarantine.reload()
                    if quarantine.crc32c != j['crc']:
                        raise Stop('generation_changed')
                record_pipeline_event('quarantined', reason=e.reason)
                for label in ('decrypted', 'staging'):
                    for blob in bucket.list_blobs(prefix=get_storage_prefix(label) + j['uid'] + '/'):
                        blob.delete(if_generation_match=blob.generation)
                for a in list(s['base']):
                    if s['base'][a].get('legacy'):
                        del s['base'][a]
                s.pop('active')
                s.pop('history_checked', None)
            elif e.reason in ('uncertain', 'partial', 'ambiguous_registry', 'session_expired', 'invalid_baseline', 'generation_changed', 'destination_changed'):
                j['blocked'] = e.reason
            save_job_progress()
            for a in j['accounts']:
                if a not in j.get('done', []):
                    record_account_status(j, a, 'failed', e.reason)
            return build_workflow_response(j, failed=True)

def is_transient_cloud_error(exc):
    code = getattr(exc, 'code', None)
    return isinstance(exc, (TimeoutError, ConnectionError)) or code in (408, 429, 500, 502, 503, 504) or type(exc).__name__ in ('RetryError', 'ServiceUnavailable', 'TooManyRequests', 'DeadlineExceeded', 'TransportError', 'ReadTimeout')

def create_service_app(service, worker):
    validate_storage_prefixes(service)
    app = Flask(service)

    @app.post('/')
    def handle_workflow_request():
        b = {}
        try:
            b = request.get_json()
            reset_event_context(execution_id=b.get('run', b.get('execution')), stream=b.get('stream'), phase=b.get('action', service))
            if service == 'decrypt' and b.get('action') == 'discover':
                with acquire_lease('discovery', 400):
                    return discover_and_queue_snapshots(b['execution'])
            return advance_snapshot_job(b, service, worker)
        except Exception as e:
            reason = getattr(e, 'reason', type(e).__name__)
            if reason == 'busy' and isinstance(b, dict) and (b.get('action') != 'discover'):
                return dict(phase='prepare', failed=False, delay=20)
            if reason == 'busy' or is_transient_cloud_error(e):
                record_pipeline_event('infrastructure_retry', 'INFO', type(e).__name__)
                return (dict(failed=False, phase='retry', delay=0), 503)
            reason = reason if isinstance(e, Stop) else type(e).__name__
            record_pipeline_event('pipeline_failure', 'ERROR', reason)
            return (dict(failed=True, phase='error', delay=0, reason=reason), 400)
    return app

def submit_with_checkpoint(j, save_job_progress, fn):
    j['sending'] = True
    save_job_progress()
    try:
        data = fn()
    except Stop as e:
        if e.reason != 'uncertain':
            j.pop('sending')
            save_job_progress()
        raise
    j.pop('sending')
    return data

def resolve_audience_id(j, s, a, save_job_progress, create):
    update_event_context(accounts=a, phase='upload', operation='audience_lookup', batch=None, request_id=None)
    if a in j['ids']:
        return j['ids'][a]
    aid = lookup_or_register_audience(j, a)
    b = s['base'].get(a, {})
    if b.get('audience') and b['audience'] != aid:
        raise Stop('destination_changed')
    if b.get('legacy') and j['platform'] == 'GMP':
        s.setdefault('legacy_sources', {})[a] = b['file']
        log_pipeline_message('legacy_baseline_inferred', 'WARNING', account=a, stream=j['stream'])
        s.setdefault('unreconciled', []).append(a)
    if not aid:
        if b:
            raise Stop('ambiguous_registry')
        if a not in j.setdefault('created_ids', {}):
            j['created_ids'][a] = submit_with_checkpoint(j, save_job_progress, create)
            save_job_progress()
        aid = j['created_ids'][a]
        lookup_or_register_audience(j, a, aid)
    elif not b and j['platform'] == 'META' and (a not in j.get('created_ids', {})):
        log_pipeline_message('meta_existing_without_baseline', 'WARNING', stream=j['stream'], account=a)
        if get_setting('ALLOW_META_WITHOUT_BASELINE', 'false') != 'true':
            raise Stop('missing_meta_baseline')
    elif not b and j['platform'] == 'GMP' and (a not in j.get('created_ids', {})):
        log_pipeline_message('historical_membership_unknown', 'WARNING', stream=j['stream'], account=a)
        s.setdefault('unreconciled', []).append(a)
    record_account_status(j, a, 'in_progress')
    j['ids'][a] = aid
    save_job_progress()
    return aid

def record_chunk_event(j, request_id, operation, seq, accounts, state):
    rows = [dict(id=build_state_key(j['uid'], operation, seq, a, request_id, state), file_name=j['file'][:-4], timestamp=dt.datetime.now(dt.timezone.utc).isoformat(), idempotency_key=build_state_key(j['uid'], operation, seq, a), chunk_number=seq, status=state, retry_count=j.get('attempts', 0), customer_id=a, execution_id=j['execution'], operation_type=operation, request_id=str(request_id), platform=j['platform']) for a in accounts]
    try:
        if bq.insert_rows_json(get_table_reference('chunk_log').strip('`'), rows, row_ids=[r['id'] for r in rows], timeout=10):
            log_pipeline_message('chunk_audit_failed', 'WARNING', stream=j['stream'])
    except Exception:
        log_pipeline_message('chunk_audit_failed', 'WARNING', stream=j['stream'])
