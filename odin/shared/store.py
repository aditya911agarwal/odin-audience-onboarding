import os, json, time, re, uuid, contextlib
from google.cloud import storage, bigquery, secretmanager
from google.api_core.exceptions import NotFound, PreconditionFailed
from core import get_setting, Stop, build_state_key
g = storage.Client()
bq = bigquery.Client()
bucket = g.bucket(get_setting('GCS_BUCKET_NAME'))
root = get_setting('STATE_PREFIX', 'state-v2/')

def get_storage_prefix(label):
    return get_setting('GCS_' + label.upper() + '_PREFIX', label + '/')

def validate_storage_prefixes(service):
    labels = ['encrypted', 'decrypted', 'processed', 'error', 'staging']
    if service == 'decrypt':
        labels.append('outdated')
    paths = [root] + [get_storage_prefix(label) for label in labels]
    for index, path in enumerate(paths):
        if not path.endswith('/') or path.startswith('/') or '..' in path:
            raise ValueError('invalid prefix')
        if any(path.startswith(other) for i, other in enumerate(paths) if i != index):
            raise ValueError('overlapping prefixes')

def read_secret(name):
    return secretmanager.SecretManagerServiceClient().access_secret_version(request={'name': f'projects/{g.project}/secrets/{get_setting(name)}/versions/latest'}).payload.data

def log_pipeline_message(label, severity='INFO', **fields):
    if severity in ('WARNING', 'ERROR'):
        details = {k: v for k, v in fields.items() if k in ('stream', 'reason', 'request_id', 'filename', 'platform', 'operation')}
        if 'account' in fields:
            details['accounts'] = str(fields['account'])
        record_pipeline_event(label, severity, **details)
    else:
        print(json.dumps(dict(severity=severity, message=label, **fields)), flush=True)

def read_checkpoint(path):
    b = bucket.blob(path)
    try:
        b.reload()
        return (json.loads(b.download_as_bytes(if_generation_match=b.generation)), b.generation)
    except NotFound:
        return ({}, 0)

def write_checkpoint(path, data, gen):
    b = bucket.blob(path)
    b.upload_from_string(json.dumps(data), content_type='application/json', if_generation_match=gen)
    return b.generation

@contextlib.contextmanager
def acquire_lease(label, ttl):
    path = root + 'locks/' + label
    try:
        item, gen = read_checkpoint(path)
        if item.get('until', 0) > time.time():
            raise Stop('busy', 15)
        token = write_checkpoint(path, dict(until=time.time() + ttl, owner=uuid.uuid4().hex), gen)
    except PreconditionFailed:
        raise Stop('busy', 15)
    try:
        yield
    finally:
        try:
            bucket.blob(path).delete(if_generation_match=token)
        except (PreconditionFailed, NotFound):
            pass

def copy_verify_and_optionally_delete(src, dst, delete=True):
    if not src.generation:
        src.reload()
    out = bucket.blob(dst)
    try:
        token = None
        while True:
            token, _, _ = out.rewrite(src, token=token, if_generation_match=0, if_source_generation_match=src.generation)
            if not token:
                break
    except PreconditionFailed:
        pass
    out.reload()
    if not src.crc32c or out.crc32c != src.crc32c or out.size != src.size:
        raise Stop('transfer_conflict')
    if delete:
        src.bucket.blob(src.name).delete(if_generation_match=src.generation)
    return out

def move_storage_object(src, dst):
    if not src.generation:
        if not src.exists():
            return
        src.reload()
    from urllib.parse import quote
    url = '/b/' + bucket.name + '/o/' + quote(src.name, safe='') + '/moveTo/o/' + quote(dst, safe='')
    try:
        g._connection.api_request(method='POST', path=url, query_params={'ifSourceGenerationMatch': src.generation, 'ifGenerationMatch': 0})
    except PreconditionFailed:
        copy_verify_and_optionally_delete(src, dst)

def get_table_reference(t):
    name = get_setting('BQ_' + t.upper() + '_TABLE', get_setting('BQ_TABLE_ID', 'log') if t == 'log' else t)
    ds = get_setting('BQ_DATASET_ID')
    if not all((re.fullmatch('[a-zA-Z0-9_]+', s) for s in (ds, name))):
        raise ValueError('table')
    return f'`{g.project}.{ds}.{name}`'

def run_bigquery_sql(sql, **args):
    params = [bigquery.ScalarQueryParameter(k, 'STRING', str(v)) for k, v in args.items()]
    return list(bq.query(sql, location=get_setting('BQ_LOCATION', 'EU'), job_config=bigquery.QueryJobConfig(query_parameters=params)).result())

def lookup_or_register_audience(j, a, aid=None):
    t = get_table_reference('audience_registry')
    args = dict(n=j['name'], a=a, k=j['kind'], p=j['platform'])
    cond = 'customer_id=@a AND audience_name=@n AND audience_type=@k AND (platform=@p OR platform IS NULL)'
    if aid is None:
        rows = run_bigquery_sql(f'SELECT DISTINCT audience_id FROM {t} WHERE {cond}', **args)
        if len(rows) > 1:
            raise Stop('ambiguous_registry')
        return rows[0].audience_id if rows else None
    run_bigquery_sql(f'MERGE {t} T USING (SELECT 1 AS marker) S ON {cond}\n    WHEN MATCHED THEN UPDATE SET platform=@p,last_updated=CURRENT_TIMESTAMP()\n    WHEN NOT MATCHED THEN INSERT(filename,customer_id,audience_type,audience_id,audience_name,created_at,last_updated,platform)\n    VALUES(@n,@a,@k,@id,@n,CURRENT_TIMESTAMP(),CURRENT_TIMESTAMP(),@p)', id=aid, **args)

def record_account_status(j, a, account_status, reason=''):
    sql = f"MERGE {get_table_reference('status')} T USING (SELECT 1 AS marker) S\n    ON filename=@f AND customerid=@a AND (platform=@p OR platform IS NULL)\n    WHEN MATCHED THEN UPDATE SET status=@r,updated_at=CURRENT_TIMESTAMP(),execution_id=@e,platform=@p\n    WHEN NOT MATCHED THEN INSERT(filename,customerid,status,updated_at,execution_id,platform)\n    VALUES(@f,@a,@r,CURRENT_TIMESTAMP(),@e,@p);\n    INSERT INTO {get_table_reference('log')}(filename,operation,destination,result,log,ts)\n    VALUES(@f,@r,@dest,@label,CONCAT('customer=',@a,' execution=',@e,' ',@reason),CURRENT_TIMESTAMP());"
    run_bigquery_sql(sql, f=j['file'][:-4], a=a, p=j['platform'], e=j['execution'], r=account_status, reason=reason, dest='FB' if j['platform'] == 'META' else 'GMP', label={'completed': 'Success', 'failed': 'Failure'}.get(account_status, account_status))
from contextvars import ContextVar
from datetime import datetime, timezone, timedelta
_context = ContextVar('request_details', default={})

def load_account_routes():
    current = _context.get()
    if 'routes' not in current:
        config = json.loads(read_secret('ACCOUNTS_SECRET'))
        if not isinstance(config, dict) or set(config) != {'GMP', 'META'}:
            raise Stop('account_config')
        update_event_context(routes=config)
    return _context.get()['routes']

def update_event_context(**values):
    _context.set({**_context.get(), **values})

def reset_event_context(**values):
    _context.set(values)

def record_pipeline_event(name, severity='INFO', reason='', delay=0, attempt=0, **specific):
    d = {**_context.get(), **specific}
    now = datetime.now(timezone.utc)
    row = {k: d.get(k) for k in ('execution_id', 'stream', 'filename', 'platform', 'accounts', 'phase', 'http_status', 'api_code', 'batch', 'operation', 'request_id')}
    row.update(event_id=uuid.uuid4().hex, ts=now.isoformat(), event=name, severity=severity, reason=reason, delay_seconds=int(delay), attempt=int(attempt), next_retry_at=(now + timedelta(seconds=delay)).isoformat() if delay else None)
    print(json.dumps(dict(row, message=name)), flush=True)
    try:
        errors = bq.insert_rows_json(get_table_reference('pipeline_events').strip('`'), [row], row_ids=[row['event_id']], retry=None, timeout=8)
        if not errors:
            return
    except Exception:
        pass
    print(json.dumps(dict(severity='WARNING', message='event_sink_failed', event_id=row['event_id'])), flush=True)
