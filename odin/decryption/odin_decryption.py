from engine import *
import subprocess, tempfile, pathlib

def decrypt_snapshot(src, dst):
    with tempfile.TemporaryDirectory() as home:
        args = ['gpg', '--homedir', home, '--batch', '--no-tty', '--pinentry-mode', 'loopback']

        def run_gpg_command(options, data, timeout):
            r = subprocess.run(args + options, input=data, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout)
            if r.returncode:
                raise Stop('decrypt_failed')
        try:
            run_gpg_command(['--import'], read_secret('SECRET_PRIVATE_KEY'), 30)
            ip, op = (home + '/data.gpg', home + '/snapshot.csv')
            src.download_to_filename(ip, if_generation_match=src.generation)
            run_gpg_command(['--passphrase-fd', '0', '--output', op, '--decrypt', ip], read_secret('SECRET_PASSPHRASE').rstrip(b'\r\n') + b'\n', 180)
            if not pathlib.Path(op).stat().st_size:
                raise Stop('invalid_data')
            bucket.blob(dst).upload_from_filename(op, if_generation_match=0)
        finally:
            subprocess.run(['gpgconf', '--homedir', home, '--kill', 'gpg-agent'], check=False)
app = create_service_app('decrypt', decrypt_snapshot)
