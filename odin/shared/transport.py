import requests, time, json, email.utils, datetime as dt
from core import Stop, get_setting
from store import update_event_context, record_pipeline_event

def parse_retry_after(value):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        try:
            return max(0, int(email.utils.parsedate_to_datetime(value).timestamp() - time.time()))
        except Exception:
            return 0

class Client:

    def __init__(self, base, token, rpm):
        self.base, self.token, self.rpm = (base, token, rpm)
        self.http = requests.Session()
        self.next = 0

    def send_request(self, method, path, body=None, params=None, headers=None):
        for attempt in range(2):
            update_event_context(http_status=None, api_code=None)
            token = self.token(attempt == 1)
            if self.next - time.monotonic() > 5:
                raise Stop('rate', int(self.next - time.monotonic()) + 1)
            time.sleep(max(0, self.next - time.monotonic()))
            self.next = time.monotonic() + 60 / self.rpm
            try:
                r = self.http.request(method, self.base + '/' + path, headers={'Authorization': 'Bearer ' + token, **(headers or {})}, json=body, params=params, timeout=(8, 65), allow_redirects=False)
            except requests.RequestException:
                raise Stop('server' if method == 'GET' else 'uncertain')
            try:
                data = r.json()
            except ValueError:
                data = {}
            err = data.get('error', {})
            code = err.get('code')
            sub = err.get('error_subcode')
            update_event_context(http_status=r.status_code, api_code=str(sub or code or '')[:24])
            wait = parse_retry_after(r.headers.get('Retry-After'))
            if r.status_code == 401 or code == 190:
                if not attempt:
                    record_pipeline_event('token_refresh', reason='auth', attempt=1)
                    continue
                raise Stop('auth')
            if 'PerDay' in json.dumps(err):
                raise Stop('quota', wait)
            if code == 80003 or sub == 2446079 or r.status_code == 429 or (code in (4, 17, 32, 613)):
                try:
                    for limits in json.loads(r.headers.get('X-Business-Use-Case-Usage', '{}')).values():
                        for item in limits:
                            wait = max(wait, 60 * int(item.get('estimated_time_to_regain_access', 0)))
                except (TypeError, ValueError, AttributeError):
                    pass
                raise Stop('rate', wait)
            if code == 2650 or sub == 1870145:
                raise Stop('rate', wait)
            if r.status_code >= 500 or r.status_code == 408 or err.get('is_transient'):
                raise Stop('server' if method == 'GET' else 'uncertain', wait)
            if r.status_code == 403:
                raise Stop('permission')
            if not 200 <= r.status_code < 300 or err:
                raise Stop('rejected')
            if not data:
                raise Stop('server' if method == 'GET' else 'uncertain')
            try:
                usage = json.loads(r.headers.get('X-Business-Use-Case-Usage', '{}'))
                for values in usage.values():
                    for row in values:
                        if max((row.get(k, 0) for k in ('call_count', 'total_cputime', 'total_time'))) >= 85:
                            self.next = max(self.next, time.monotonic() + max(2, 60 * row.get('estimated_time_to_regain_access', 0)))
            except (TypeError, ValueError, AttributeError):
                pass
            return data
