"""Check local defaults and shared-token selection without system installation."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'clients'))
spec = importlib.util.spec_from_file_location('local_launcher', root / 'clients/local_mailbridge.py')
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)

with tempfile.TemporaryDirectory() as directory:
    config = Path(directory) / '.mailbridge/config.json'
    token = Path(directory) / 'shared.token'
    token.write_text('a' * 64 + '\n')
    with patch.object(sys, 'argv', ['mailbridge', '--config', str(config), 'inbox']), \
         patch.object(launcher.pwd, 'getpwuid', return_value=SimpleNamespace(pw_name='seodev')), \
         patch.object(launcher, 'load_token', return_value='a' * 64), \
         patch.dict(os.environ, {'MAILBRIDGE_TOKEN': 'stale-token'}), \
         patch.object(launcher, 'main') as main:
        launcher.run()
        assert os.environ['MAILBRIDGE_TOKEN'] == 'a' * 64
        main.assert_called_once()
    data = json.loads(config.read_text())
    assert data['address'] == 'seodev@hymecymeyseh.fun'
    assert data['url'] == 'http://127.0.0.1:8787'
    assert config.stat().st_mode & 0o777 == 0o600
    assert config.parent.stat().st_mode & 0o777 == 0o700
    data['address'] = 'auroraixion@hymecymeyseh.fun'
    config.write_text(json.dumps(data))
    with patch.object(sys, 'argv', ['mailbridge', '--config', str(config), 'inbox']), \
         patch.object(launcher, 'load_token', return_value='a' * 64), patch.dict(os.environ), \
         patch.object(launcher, 'main'):
        launcher.run()
    assert json.loads(config.read_text()) == data
    personal = config.parent / 'shared.token'
    personal.write_text('b' * 64)
    personal.chmod(0o600)
    with patch.object(launcher.pwd, 'getpwuid', return_value=SimpleNamespace(pw_dir=directory)):
        assert launcher.load_token() == 'b' * 64
        personal.chmod(0o644)
        try:
            launcher.load_token()
        except ValueError:
            pass
        else:
            raise AssertionError('Public token should be rejected')
        personal.unlink()
        personal.symlink_to(token)
        try:
            launcher.load_token()
        except OSError:
            pass
        else:
            raise AssertionError('Symlink token should be rejected')
print('PASS: local mailbox defaults, private configuration, saved config preservation, stale-token override')
