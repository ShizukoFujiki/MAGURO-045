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
        service_names = {line.split()[0] for line in services}
        required_queue_services = {
            'pickup', 'cleanup', 'qmgr', 'smtp', 'relay', 'showq', 'error',
        }
        assert required_queue_services <= service_names, service_names
        assert postconf('-h', 'inet_interfaces') == 'loopback-only'
        assert postconf('-h', 'smtpd_tls_security_level') == 'encrypt'
        assert postconf('-h', 'smtpd_tls_auth_only') == 'yes'
        assert postconf('-h', 'smtpd_sasl_auth_enable') == 'yes'
        assert postconf('-h', 'smtpd_sasl_type') == 'dovecot'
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

        # Parse the optional capture-only runtime profile in another private
        # Postfix config directory. It cannot inherit routes from main.cf.
        capture = Path(temp) / 'capture'
        capture.mkdir()
        shutil.copyfile(PROJECT / 'deploy/postfix-pilot/capture-main.cf', capture / 'main.cf')
        shutil.copyfile(PROJECT / 'deploy/postfix-pilot/master.cf', capture / 'master.cf')
        def capture_conf(*args):
            result = subprocess.run(['/usr/sbin/postconf', '-c', str(capture), *args],
                                    check=True, capture_output=True, text=True)
            assert not result.stderr, result.stderr
            return result.stdout.strip()

        capture_conf('-n')
        capture_services = capture_conf('-M').splitlines()
        capture_listeners = [line.split()[0] for line in capture_services
                             if line.split()[1] == 'inet']
        assert capture_listeners == ['127.0.0.1:1587'], capture_listeners
        assert required_queue_services <= {line.split()[0] for line in capture_services}
        assert capture_conf('-h', 'smtpd_milters') == 'unix:/run/mailbridge-submission-pilot/milter.sock'
        assert capture_conf('-h', 'milter_default_action') == 'tempfail'
        assert capture_conf('-h', 'milter_protocol') == '6'
        assert capture_conf('-h', 'smtpd_data_restrictions') == ''
        assert capture_conf('-h', 'default_transport') == 'smtp:[127.0.0.1]:2526'
        for parameter in ('transport_maps', 'relayhost', 'content_filter',
                          'smtp_fallback_relay',
                          'sender_dependent_default_transport_maps',
                          'sender_dependent_relayhost_maps', 'fallback_transport'):
            assert capture_conf('-h', parameter) == '', (parameter, capture_conf('-h', parameter))
        assert capture_conf('-h', 'relay_transport') == 'smtp:[127.0.0.1]:2526'
        assert capture_conf('-h', 'local_transport').startswith('error:')
        assert capture_conf('-h', 'virtual_transport').startswith('error:')
    print('PASS: Postfix parses the staged policy and capture-only profile, enforces fail-closed Milter handling and explicit loopback transports; no daemon or delivery started.')


if __name__ == '__main__':
    main()
