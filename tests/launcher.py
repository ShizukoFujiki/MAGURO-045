"""Test persistent startup without touching the user's live service or credentials."""
from pathlib import Path
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

root = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(dir=root / 'build', prefix='launcher-') as tmp:
    project = Path(tmp)
    for folder in ('scripts', 'src'):
        shutil.copytree(root / folder, project / folder)
    for name in ('Makefile', 'start-mailbridge.sh'):
        shutil.copy(root / name, project / name)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    cmd = ['bash', str(project / 'start-mailbridge.sh'), '--port', str(port)]
    env = {**os.environ, 'MAILBRIDGE_TOKEN': 'ignored-environment-token'}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def start():
        proc = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        for _ in range(150):
            if proc.poll() is not None:
                raise AssertionError(proc.stderr.read().decode())
            try:
                token = (project / '.runtime/server.token').read_text().strip()
                req = urllib.request.Request(f'http://127.0.0.1:{port}/v1/health', headers={'Authorization': 'Bearer ' + token})
                with opener.open(req, timeout=.5) as response:
                    assert response.status == 200
                return proc, token
            except OSError:
                time.sleep(.05)
        proc.terminate(); proc.wait(timeout=5)
        raise AssertionError('startup timed out')
    proc, token = start()
    try:
        assert len(token) == 64
        assert (project / '.runtime/server.token').stat().st_mode & 0o777 == 0o600
        second = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        assert second.returncode == 0 and 'already running' in second.stdout
        shown = subprocess.run(cmd + ['--show-token'], capture_output=True, text=True, timeout=5)
        assert shown.stdout.strip() == token
    finally:
        proc.terminate(); proc.wait(timeout=5); proc.stderr.close()
    proc, restored = start()
    try:
        assert restored == token
    finally:
        proc.terminate(); proc.wait(timeout=5); proc.stderr.close()
print('PASS: launcher startup, private token storage, duplicate launch, token retrieval and restart reuse')
