import os, re, hashlib, json, datetime as dt, itertools, random
from zoneinfo import ZoneInfo

def get_setting(k, d=None):
    v = os.getenv(k, d)
    if v is None or v == '':
        raise ValueError(k)
    return v

def build_state_key(*v):
    return hashlib.sha256(json.dumps(v, sort_keys=True).encode()).hexdigest()

class Stop(Exception):

    def __init__(self, reason, wait=0):
        self.reason, self.wait = (reason, wait)
        super().__init__(reason)
PAT = '(?P<kind>EMAIL|PHONENUMBER|DEVICEID)_(?P<name>[A-Za-z0-9][A-Za-z0-9_.-]*)_(?P<platform>GMP|META)_(?P<date>[0-9]{8})_(?P<time>[0-9]{6})[.]csv[.]gpg'

def parse_snapshot_filename(f):
    m = re.fullmatch(get_setting('FILE_PATTERN', PAT), f)
    if not m or '/' in f or len(f) > 230:
        raise Stop('invalid_filename')
    k, n, p, d, t = (m[x] for x in ('kind', 'name', 'platform', 'date', 'time'))
    if p not in ('META', 'GMP') or k not in ('EMAIL', 'PHONENUMBER', 'DEVICEID'):
        raise Stop('invalid_filename')
    try:
        stamp = dt.datetime.strptime(d + t, '%Y%m%d%H%M%S').strftime('%Y%m%d%H%M%S')
    except ValueError:
        raise Stop('invalid_filename')
    return dict(file=f, kind=k, name=n, platform=p, stamp=stamp, stream=build_state_key(p, n, k))

def validate_and_deduplicate_rows(lines, kind):
    valid = re.compile(get_setting('DEVICE_PATTERN', '[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}').encode() if kind == 'DEVICEID' else b'[0-9a-fA-F]{64}')
    rows = []
    bad = total = 0
    for line in lines:
        total += 1
        v = line.strip()
        if valid.fullmatch(v):
            rows.append(v if kind == 'DEVICEID' else v.lower())
        else:
            bad += 1
    if not rows or bad * 100 > total * float(get_setting('MAX_INVALID_PCT', '5')):
        raise Stop('invalid_data')
    rows.sort()
    return ((v for v, _ in itertools.groupby(rows)), total, bad)

def compare_sorted_snapshots(old, new, add, remove):
    old, new = (iter(old), iter(new))
    a, b = (next(old, None), next(new, None))
    plus = minus = prior = 0
    while a is not None or b is not None:
        if a is None or (b is not None and b < a):
            add(b)
            plus += 1
            b = next(new, None)
        elif a == b:
            prior += 1
            a, b = (next(old, None), next(new, None))
        else:
            remove(a)
            minus += 1
            prior += 1
            a = next(old, None)
    if not prior:
        raise Stop('invalid_baseline')
    return (plus, minus, prior)

def check_removal_threshold(minus, prior):
    if minus * 100 > prior * float(get_setting('MAX_REMOVAL_PCT', '30')):
        raise Stop('removal_hold')

def select_upload_mode(platform, previous, age):
    if platform == 'META':
        return 'REPLACE'
    if not previous or age >= int(get_setting('REFRESH_DAYS', '365')):
        return 'FULL'
    return 'DELTA'

def calculate_retry_delay(reason, n, now, suggested=0):
    if reason == 'quota':
        zone = ZoneInfo('America/Los_Angeles')
        day = dt.datetime.fromtimestamp(now, zone).date() + dt.timedelta(days=1)
        return max(suggested, int(dt.datetime.combine(day, dt.time(0, 2), zone).timestamp() - now))
    if reason not in ('rate', 'server'):
        return 0
    seq = list(map(int, (get_setting('RATE_DELAYS', '60,120,240,480,960,1800') if reason == 'rate' else get_setting('SERVER_DELAYS', '300,600,1200,2400,3600')).split(',')))
    limit = int(get_setting('RATE_MAX_ATTEMPTS', '14')) if reason == 'rate' else len(seq)
    if not seq or min(seq) <= 0:
        raise ValueError('Invalid backoff')
    return max(seq[min(n, len(seq) - 1)] + random.randint(0, 10), suggested) if n < limit else 0

def get_platform_accounts(p):
    if os.getenv('ACCOUNTS_SECRET'):
        from store import load_account_routes
        data = load_account_routes()[p]
    else:
        data = json.loads(get_setting('GOOGLE_ACCOUNTS' if p == 'GMP' else 'META_ACCOUNTS', '{}' if p == 'GMP' else '[]'))
    if p == 'META':
        if not isinstance(data, list) or len(set(data)) != len(data):
            raise Stop('account_config')
        data = dict.fromkeys(data, '')
    if not isinstance(data, dict) or any((not re.fullmatch('[0-9]+', a) or not isinstance(b, str) or (b and (not b.isdigit())) for a, b in data.items())):
        raise Stop('account_config')
    return data
