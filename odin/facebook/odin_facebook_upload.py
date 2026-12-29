from engine import *
from transport import Client
import secrets
SCHEMA = {'EMAIL': 'EMAIL_SHA256', 'PHONENUMBER': 'PHONE_SHA256', 'DEVICEID': 'MOBILE_ADVERTISER_ID'}

def create_meta_client():
    token = None

    def get_meta_token(force):
        nonlocal token
        if not token or force:
            token = read_secret('META_TOKEN_SECRET').decode().strip()
        return token
    return Client('https://graph.facebook.com/' + get_setting('META_VERSION'), get_meta_token, float(get_setting('META_RPM', '65')))

def is_meta_audience_ready(c, aid):
    data = c.send_request('GET', aid, params={'fields': 'operation_status'})
    operation_status = data.get('operation_status', {})
    text = operation_status.get('description', '').lower().replace(' ', '_')
    if operation_status.get('code') == 471 or 'error' in text or 'fail' in text:
        raise Stop('partial')
    return operation_status.get('code') == 200 or text == 'normal'

def replace_meta_audience(c, j, s, p, a, save, end):

    def create_meta_audience():
        return str(c.send_request('POST', 'act_' + a + '/customaudiences', dict(name=j['name'] + '_' + j['kind'], subtype='CUSTOM', customer_file_source=get_setting('META_SOURCE', 'USER_PROVIDED_ONLY'), description=get_setting('UPLOADED_BY', 'CRM')))['id'])
    aid = resolve_audience_id(j, s, a, save, create_meta_audience)
    session = j.setdefault('sessions', {}).get(a)
    if not session:
        if not is_meta_audience_ready(c, aid):
            raise Stop('rate', 60)
        session = dict(id=secrets.randbelow(2 ** 52) + 1, seq=0, offset=0, count=0, start=time.time(), size=int(get_setting('BATCH_SIZE', '10000')))
        if not 1 <= session['size'] <= 10000:
            raise Stop('batch_config')
        j['sessions'][a] = session
        save()
    if session.get('final'):
        if time.time() - session['final'] > 86400:
            raise Stop('uncertain')
        if not is_meta_audience_ready(c, aid):
            return 60
        commit_account_snapshot(j, s, a, 'REPLACE', save)
        return 0
    for values, offset in read_batches_from_offset(j['current'], session['size'], session['offset']):
        if time.monotonic() > end:
            return 1
        if time.time() - session['start'] > min(int(get_setting('META_SESSION_SECONDS', '5250')), 5300):
            raise Stop('session_expired')
        count = session['count'] + len(values)
        if count > j['count']:
            raise Stop('invalid_baseline')
        last = count == j['count']
        seq = session['seq'] + 1
        payload = {'session': dict(session_id=session['id'], batch_seq=seq, last_batch_flag=last, estimated_num_total=j['count']), 'payload': dict(schema=SCHEMA[j['kind']], data=values)}
        update_event_context(operation='REPLACE', accounts=a, batch=seq, request_id=str(session['id']))
        r = submit_with_checkpoint(j, save, lambda: c.send_request('POST', aid + '/usersreplace', payload))
        if int(r.get('num_invalid_entries', 0)) or str(r.get('session_id', session['id'])) != str(session['id']):
            raise Stop('partial')
        session.update(seq=seq, offset=offset, count=count)
        if last:
            session['final'] = time.time()
        save()
        record_chunk_event(j, session['id'], 'REPLACE', seq, [a], 'submitted')
        if last:
            return 60
        if c.next - time.monotonic() > 5:
            return int(c.next - time.monotonic()) + 1
    raise Stop('invalid_baseline')

def upload_meta_audiences(j, s, save, end):
    if j.get('sending'):
        raise Stop('uncertain')
    with acquire_lease('meta-platform', 1950):
        c = create_meta_client()
        delay = 0
        for p in j['plans']:
            for a in p['accounts']:
                if a in j['done']:
                    continue
                if time.monotonic() > end:
                    return 1
                wait = replace_meta_audience(c, j, s, p, a, save, end)
                if wait == 1 or (wait and (not j['sessions'][a].get('final'))):
                    return wait
                if wait:
                    delay = wait
        return delay
app = create_service_app('META', upload_meta_audiences)
