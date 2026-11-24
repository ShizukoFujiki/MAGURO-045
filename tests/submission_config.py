#!/usr/bin/env python3
"""Validate the staged submission policy with installed Postfix; starts no daemon."""
from pathlib import Path
import shutil
import subprocess
import tempfile

PROJECT = Path(__file__).resolve().parent.parent


def main():
    with tempfile.TemporaryDirectory(prefix='mailbridge-submission-config-') as temp:
        config = Path(temp)
        for name in ('main.cf', 'master.cf', 'sender_owners'):
            shutil.copyfile(PROJECT / 'deploy/postfix-pilot' / name, config / name)

        def postconf(*args):
            result = subprocess.run(['/usr/sbin/postconf', '-c', temp, *args],
                                    check=True, capture_output=True, text=True)
            assert not result.stderr, result.stderr
            return result.stdout.strip()

        # Parse the complete configuration, including master.cf, using Postfix.
        postconf('-n')
        services = postconf('-M').splitlines()
        listeners = [line.split()[0] for line in services if line.split()[1] == 'inet']
        assert listeners == ['127.0.0.1:1587'], listeners
        assert postconf('-h', 'inet_interfaces') == 'loopback-only'
        assert postconf('-h', 'smtpd_tls_security_level') == 'encrypt'
        assert postconf('-h', 'smtpd_tls_auth_only') == 'yes'
        assert postconf('-h', 'smtpd_sasl_auth_enable') == 'yes'
        assert postconf('-h', 'smtpd_sasl_type') == 'dovecot'
        # The capture-and-discard prototype is test-only and must never be
        # enabled by the staged policy. DATA stays rejected until a delivery
        # design is reviewed and the disposable runtime path passes.
        assert postconf('-h', 'smtpd_milters') == ''
        assert postconf('-h', 'smtpd_sender_restrictions') == 'reject_authenticated_sender_login_mismatch'
        for parameter in ('smtpd_relay_restrictions', 'smtpd_recipient_restrictions'):
            assert postconf('-h', parameter) == 'permit_sasl_authenticated, reject'
        assert postconf('-h', 'smtpd_data_restrictions') == 'reject'

        # Query the real lookup implementation; no compiled map or live config.
        for sender, expected in (
            ('pilot@hymecymeyseh.fun', 'pilot@hymecymeyseh.fun'),
            ('other@hymecymeyseh.fun', 'other@hymecymeyseh.fun'),
            ('missing@hymecymeyseh.fun', ''),
            ('pilot@outside.example', ''),
            ('@hymecymeyseh.fun', ''),
            ('pilot', ''),
        ):
            result = subprocess.run(
                ['/usr/sbin/postmap', '-q', sender, f'texthash:{config / "sender_owners"}'],
                capture_output=True, text=True)
            assert result.returncode == (0 if expected else 1), result.stderr
            assert not result.stderr, result.stderr
            assert result.stdout.strip() == expected, (sender, result.stdout)
    print('PASS: Postfix parses staged submission config, loopback listener, TLS/auth policy and exact sender maps; no daemon or delivery started.')


if __name__ == '__main__':
    main()
