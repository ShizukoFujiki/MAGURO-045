"""Verify safe restart handling for Dovecot's private staging runtime."""
import importlib.util
from pathlib import Path
import stat
import tempfile
import unittest

source = Path(__file__).resolve().parents[1] / 'scripts/dovecot_claude_staging.py'
spec = importlib.util.spec_from_file_location('dovecot_claude_staging', source)
staging = importlib.util.module_from_spec(spec)
spec.loader.exec_module(staging)


class RuntimeDirectoryTests(unittest.TestCase):
    def test_dovecot_owned_base_mode_is_restored_before_restart(self):
        with tempfile.TemporaryDirectory(prefix='dovecot-private-parent-') as temp:
            parent = Path(temp)
            parent.chmod(0o700)
            runtime = parent / 'run'
            runtime.mkdir(mode=0o755)
            runtime.chmod(0o755)
            staging.private_runtime_directory(runtime, dovecot_base=True)
            self.assertEqual(stat.S_IMODE(runtime.stat().st_mode), 0o700)

    def test_other_staging_directories_reject_open_modes(self):
        with tempfile.TemporaryDirectory(prefix='dovecot-private-parent-') as temp:
            parent = Path(temp)
            parent.chmod(0o700)
            runtime = parent / 'state'
            runtime.mkdir(mode=0o755)
            runtime.chmod(0o755)
            with self.assertRaises(RuntimeError):
                staging.private_runtime_directory(runtime)

    def test_unexpected_open_dovecot_base_mode_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix='dovecot-private-parent-') as temp:
            parent = Path(temp)
            parent.chmod(0o700)
            runtime = parent / 'run'
            runtime.mkdir(mode=0o777)
            runtime.chmod(0o777)
            with self.assertRaises(RuntimeError):
                staging.private_runtime_directory(runtime, dovecot_base=True)

    def test_symlink_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix='dovecot-private-parent-') as temp:
            parent = Path(temp)
            parent.chmod(0o700)
            target = parent / 'target'
            target.mkdir(mode=0o700)
            link = parent / 'run'
            link.symlink_to(target, target_is_directory=True)
            with self.assertRaises(RuntimeError):
                staging.private_runtime_directory(link, dovecot_base=True)


if __name__ == '__main__':
    unittest.main(verbosity=2)
