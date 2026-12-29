from engine import *
from transport import Client
from google.oauth2.service_account import Credentials
from google.auth.transport.requests import Request

def create_google_client():
    creds = None

    def get_google_access_token(force):
        nonlocal creds
        if force or not creds:
            creds = Credentials.from_service_account_info(json.loads(read_secret('GADS_ACCESS_SA_SECRET_NAME')), scopes=['https://www.googleapis.com/auth/datamanager', 'https://www.googleapis.com/auth/adwords'])
        if force or not creds.valid:
            creds.refresh(Request())
        return creds.token
    return Client('https://datamanager.googleapis.com/v1', get_google_access_token, min(300, int(get_setting('GOOGLE_RPM', '240'))))

def google_account_path(a):
    return 'accountTypes/GOOGLE_ADS/accounts/' + a

def build_google_destination(j, a):

    def build_account_reference(i):
        return dict(accountType='GOOGLE_ADS', accountId=i)
    d = dict(operatingAccount=build_account_reference(a), productDestinationId=j['ids'][a].split('/')[-1])
    if j['accounts'][a]:
        d['loginAccount'] = build_account_reference(j['accounts'][a])
    return d

def build_google_member(kind, v):
    if kind == 'DEVICEID':
        return {'mobileData': {'mobileIds': [v]}}
    return {'userData': {'userIdentifiers': [{'emailAddress' if kind == 'EMAIL' else 'phoneNumber': v}]}}

def build_google_batch(j, accounts, op, values):
    body = dict(destinations=[build_google_destination(j, a) for a in accounts], audienceMembers=[build_google_member(j['kind'], v) for v in values], encoding='HEX')
    if op == 'ADD':
        consent = get_setting('GOOGLE_CONSENT')
        if consent != 'CONSENT_GRANTED':
            raise Stop('consent_config')
        body['consent'] = dict(adUserData=consent, adPersonalization=consent)
    return body

def configure_google_audience(c, j, s, a, save):
    days = int(get_setting('MEMBERSHIP_DURATION_DAYS', '540'))
    if not 0 < int(get_setting('REFRESH_DAYS', '365')) < days <= 540:
        raise Stop('membership_config')
    duration = str(days * 86400) + 's'
    headers = {'login-account': google_account_path(j['accounts'][a])} if j['accounts'][a] else {}

    def create_google_list():
        data = {'dataSourceType': 'DATA_SOURCE_TYPE_FIRST_PARTY'}
        if j['kind'] == 'DEVICEID':
            data['appId'] = get_setting('MOBILE_APP_ID')
            info = dict(uploadKeyTypes=['MOBILE_ID'], mobileIdInfo=data)
        else:
            info = dict(uploadKeyTypes=['CONTACT_ID'], contactIdInfo=data)
        return c.send_request('POST', google_account_path(a) + '/userLists', dict(displayName=j['name'] + '_' + j['kind'], description=get_setting('UPLOADED_BY', 'CRM'), ingestedUserListInfo=info, membershipDuration=duration), headers=headers)['name']
    aid = resolve_audience_id(j, s, a, save, create_google_list)
    if a not in j.setdefault('configured', []):
        if not aid.startswith(google_account_path(a) + '/userLists/'):
            raise Stop('destination_changed')
        if c.send_request('GET', aid, headers=headers).get('membershipDuration') != duration:
            c.send_request('PATCH', aid, dict(name=aid, membershipDuration=duration), params={'updateMask': 'membershipDuration'}, headers=headers)
            if c.send_request('GET', aid, headers=headers).get('membershipDuration') != duration:
                raise Stop('membership_config')
        j['configured'].append(a)
        save()

def check_google_request_status(c, j, s, p, group, save, end):
    pending = False
    for req in group['requests']:
        if 'states' in req:
            continue
        if time.monotonic() > end:
            return 1
        if time.time() < req['check']:
            pending = True
            continue
        update_event_context(request_id=req['id'], accounts=','.join(group['accounts']), operation='POLL', batch=req['seq'])
        data = c.send_request('GET', 'requestStatus:retrieve', params={'requestId': req['id']})
        rows = data.get('requestStatusPerDestination', [])
        states = [r.get('requestStatus') for r in rows]
        if len(rows) != len(group['accounts']) or any((x not in ('SUCCESS', 'FAILED', 'PARTIAL_SUCCESS') for x in states)):
            if time.time() - req['sent'] > 86400:
                raise Stop('uncertain')
            pending = True
            req['check'] = time.time() + int(get_setting('POLL_SECONDS', '1800'))
            continue
        req['states'] = states
        save()
        for a, state in zip(group['accounts'], states):
            if state != 'SUCCESS':
                record_pipeline_event('destination_incomplete', 'WARNING', state, accounts=a)
            record_chunk_event(j, req['id'], req['op'], req['seq'], [a], state)
        if any((r.get('warningInfo') for r in rows)):
            log_pipeline_message('google_warnings', 'WARNING', request_id=req['id'])
    if pending:
        return int(get_setting('POLL_SECONDS', '1800'))
    failures = []
    for i, a in enumerate(group['accounts']):
        if a in j['done']:
            continue
        if all((r['states'][i] == 'SUCCESS' for r in group['requests'])):
            commit_account_snapshot(j, s, a, p['mode'], save)
        else:
            failures.append(a)
    if failures:
        if group.get('repairs', 0) >= int(get_setting('MAX_REPAIRS', '1')):
            raise Stop('partial')
        group.update(accounts=failures, requests=[], index=0, offset=0, seq=0, repairs=group.get('repairs', 0) + 1)
        save()
        return 60
    return 0

def upload_google_audiences(j, s, save, end):
    if j.get('sending'):
        raise Stop('uncertain')
    with acquire_lease('google-platform', 1950):
        c = create_google_client()
        size = j.setdefault('batch', int(get_setting('BATCH_SIZE', '10000')))
        if not 1 <= size <= 10000:
            raise Stop('batch_config')
        delay = 0
        for p in j['plans']:
            if 'groups' not in p:
                n = min(10, max(1, int(get_setting('GROUP_SIZE', '4'))))
                p['groups'] = [dict(accounts=p['accounts'][i:i + n], requests=[], index=0, offset=0, seq=0) for i in range(0, len(p['accounts']), n)]
                save()
            for group in p['groups']:
                accounts = group['accounts']
                if all((a in j['done'] for a in accounts)):
                    continue
                for a in accounts:
                    configure_google_audience(c, j, s, a, save)
                while group['index'] < len(p['ops']):
                    op, path, count = p['ops'][group['index']]
                    for values, offset in read_batches_from_offset(path, size, group['offset']):
                        if time.monotonic() > end:
                            return 1
                        update_event_context(operation=op, accounts=','.join(accounts), batch=group['seq'] + 1, request_id=None)
                        body = build_google_batch(j, accounts, op, values)
                        endpoint = 'audienceMembers:' + ('ingest' if op == 'ADD' else 'remove')
                        rid = submit_with_checkpoint(j, save, lambda: c.send_request('POST', endpoint, body)['requestId'])
                        group['seq'] += 1
                        group['offset'] = offset
                        group['requests'].append(dict(id=rid, seq=group['seq'], op=op, sent=time.time(), check=time.time() + int(get_setting('POLL_SECONDS', '1800'))))
                        save()
                        record_chunk_event(j, rid, op, group['seq'], accounts, 'submitted')
                    group.update(index=group['index'] + 1, offset=0)
                    save()
                pause = check_google_request_status(c, j, s, p, group, save, end)
                if pause:
                    delay = min(delay or pause, pause)
        return delay
app = create_service_app('GMP', upload_google_audiences)
