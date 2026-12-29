import yaml, subprocess, sys, os, re, tempfile
from pathlib import Path
build_keys = set('SERVICE_NAME DEPLOY_REGION AR_PROJECT_ID AR_HOSTNAME AR_REPOSITORY SA_RUNNER'.split())
shared = set('GCS_BUCKET_NAME GCS_ENCRYPTED_PREFIX GCS_DECRYPTED_PREFIX GCS_PROCESSED_PREFIX GCS_ERROR_PREFIX GCS_STAGING_PREFIX STATE_PREFIX BQ_DATASET_ID BQ_LOCATION BQ_TABLE_ID BQ_STATUS_TABLE MAX_INVALID_PCT ACCOUNTS_SECRET BQ_PIPELINE_EVENTS_TABLE'.split())
uploads = set('BQ_AUDIENCE_REGISTRY_TABLE BQ_CHUNK_LOG_TABLE UPLOADED_BY BATCH_SIZE SLICE_SECONDS MAX_REMOVAL_PCT RATE_DELAYS SERVER_DELAYS RATE_MAX_ATTEMPTS'.split())
settings = {
    'decryption': shared | set('SOURCE_BUCKET SOURCE_PREFIX DELETE_VERIFIED_SOURCE GCS_OUTDATED_PREFIX SECRET_PRIVATE_KEY SECRET_PASSPHRASE REFRESH_DAYS REFRESH_ALERT_DAYS STALE_IN_PROGRESS_MINUTES'.split()),
    'google-ads': shared | uploads | set('GADS_ACCESS_SA_SECRET_NAME GOOGLE_CONSENT GROUP_SIZE GOOGLE_RPM MEMBERSHIP_DURATION_DAYS REFRESH_DAYS POLL_SECONDS MAX_REPAIRS TRUST_LEGACY_REMOVALS MOBILE_APP_ID'.split()),
    'facebook': shared | uploads | set('META_TOKEN_SECRET META_VERSION META_RPM META_SESSION_SECONDS ALLOW_META_WITHOUT_BASELINE META_SOURCE'.split())
}
for f in Path('.').glob('*/cloudbuild.yaml'):
    d = yaml.safe_load(f.read_text())
    if f.parent.name == 'tests':
        continue
    subs = d['substitutions']
    if f.parent.name == 'workflow':
        script = d['steps'][0]['args'][1].replace('$$', '$')
        subprocess.run(['bash', '-n'], input=script, text=True, check=True)
        continue
    step = d['steps'][0]
    check = step['args']
    assert subprocess.run([sys.executable] + check, env={**os.environ, **subs}, capture_output=True).returncode != 0
    valid = {**subs, **{k: 'sample' for k in check[2:] if not subs[k]}}
    if '_GOOGLE_CONSENT' in valid:
        valid['_GOOGLE_CONSENT'] = 'CONSENT_GRANTED'
    subprocess.run([sys.executable] + check, env={**os.environ, **valid}, check=True)
    arg = d['steps'][-1]['args'][-1]
    data = re.sub('\\$\\{(_\\w+)\\}', lambda m: valid[m[1]], arg).split('^@@^')[1]
    values = dict((v.split('=', 1) for v in data.split('@@')))
    expected = settings[f.parent.name]
    assert set(values) == expected and len(data.split('@@')) == len(expected)
    assert set(subs) == {'_' + k for k in expected | build_keys}
    assert {item.split('=', 1)[0] for item in step['env']} == set(subs)
    for key in expected:
        assert key + '=${_' + key + '}' in arg.split('^@@^')[1].split('@@')
    assert values['ACCOUNTS_SECRET'] == 'sample'
    if f.parent.name != 'decryption':
        assert values['RATE_DELAYS'] == '60,120,240,480,960,1800'
        for bad in ('-1', '101', 'nan'):
            env = {**os.environ, **valid, '_MAX_REMOVAL_PCT': bad}
            assert subprocess.run([sys.executable] + check, env=env, capture_output=True).returncode != 0
    if f.parent.name == 'google-ads':
        assert valid['_REFRESH_DAYS'] == yaml.safe_load(Path('decryption/cloudbuild.yaml').read_text())['substitutions']['_REFRESH_DAYS']
    print(f, 'substitution simulation OK')
wf = yaml.safe_load(Path('workflow/odin-push-workflow.txt').read_text())
assert wf['main']['steps'][1]['discover']['retry']['max_retries'] == 8
print('Workflow and deployment syntax checks OK (offline)')
