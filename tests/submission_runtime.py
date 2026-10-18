#!/usr/bin/env python3
"""Root-only loopback checks; optional header tests use a private discard sink."""
import argparse
import base64
from email.message import EmailMessage
from email import policy
import json
import os
from pathlib import Path
import signal
import smtplib
import socket
import ssl
import subprocess
import pwd
import sys
import time
import uuid

CONFIG = Path('/etc/mailbridge-submission-pilot')
QUEUE = Path('/var/spool/mailbridge-submission-pilot')
STATE = Path('/var/lib/mailbridge-submission-pilot')
HOST = 'postoffice.hymecymeyseh.fun'
PROJECT = Path(__file__).resolve().parents[1]
RESULT = PROJECT / '.runtime/submission-runtime-result.txt'


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


class LocalSMTP(smtplib.SMTP):
    def _get_socket(self, host, port, timeout):
        return socket.create_connection(('127.0.0.1', port), timeout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--header-filter', action='store_true')
    header_mode = parser.parse_args().header_filter
    result_path = RESULT.with_name('header-filter-runtime-result.txt') if header_mode else RESULT
    require(os.geteuid() == 0, 'Run this script with sudo python3.')
    os.umask(0o077)
    RESULT.parent.mkdir(mode=0o700, exist_ok=True)
    def interrupted(signum, frame):
        raise KeyboardInterrupt(f'Interrupted by signal {signum}')
    signal.signal(signal.SIGTERM, interrupted)
    checks = []
    processes = []
    handles = []
    report = None
    restore = {}
    capture_dir = None
    filter_process = None

    def passed(message):
        checks.append('PASS: ' + message)
        print(checks[-1], flush=True)

    def postconf(name):
        return subprocess.check_output(
            ['/usr/sbin/postconf', '-c', str(CONFIG), '-h', name], text=True).strip()

    require(postconf('queue_directory') == str(QUEUE), 'Unexpected queue directory.')
    require(postconf('data_directory') == str(STATE), 'Unexpected state directory.')
    require(postconf('smtpd_data_restrictions') == 'reject', 'DATA guard must remain enabled.')
    require(postconf('inet_interfaces') == 'loopback-only', 'Loopback binding required.')
    # smtpd consults proxy maps during initialization, even with DATA blocked.
    # Add the missing internal service only to this disposable configuration.
    subprocess.run(['/usr/sbin/postconf', '-c', str(CONFIG), '-M',
                    'proxymap/unix=proxymap unix - - n - - proxymap'], check=True)
    # smtpd opens cleanup when accepting an authorized envelope, before DATA.
    # No queue manager or outbound delivery service is enabled in this pilot.
    subprocess.run(['/usr/sbin/postconf', '-c', str(CONFIG), '-M',
                    'cleanup/unix=cleanup unix n - n - 0 cleanup'], check=True)
    services = subprocess.check_output(
        ['/usr/sbin/postconf', '-c', str(CONFIG), '-M'], text=True).splitlines()
    require([s.split()[0] for s in services if s.split()[1] == 'inet'] == ['127.0.0.1:1587'],
            'Unexpected TCP listener in the test master.cf.')
    require(all(s.split()[7] in {'smtpd', 'anvil', 'tlsmgr', 'trivial-rewrite', 'proxymap', 'cleanup'}
                for s in services), 'Unexpected service: outbound delivery must stay disabled.')
    for port in (1587, 1993):
        with socket.socket() as probe:
            # Recently closed test connections may still be in TIME_WAIT.
            # Reuse those addresses, while still refusing an active listener.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(('127.0.0.1', port))
                probe.listen(1)
            except OSError as error:
                raise RuntimeError(f'Pilot port {port} is unavailable: {error}') from error
    pidfile = QUEUE / 'pid/master.pid'
    if pidfile.exists():
        pid = int(pidfile.read_text().strip())
        require(not Path(f'/proc/{pid}').exists(), 'Existing pilot master PID; inspect before testing.')
    credentials = json.loads((CONFIG / 'test-credentials.json').read_text())
    require(set(credentials) == {'pilot@hymecymeyseh.fun', 'other@hymecymeyseh.fun'},
            'Unexpected test accounts.')
    # Repair only the isolated queue copy reported by postfix check.
    resolver = QUEUE / 'etc/resolv.conf'
    if resolver.exists():
        require(not resolver.is_symlink(), 'Unexpected resolver symlink in pilot queue.')
        os.chown(resolver, 0, 0)
    logdir = STATE / ('runtime-check-' + time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()))
    logdir.mkdir(mode=0o700)

    def start(command, name):
        stream = (logdir / name).open('xb')
        handles.append(stream)
        process = subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        processes.append(process)
        return process

    def wait_port(port, process):
        for _ in range(100):
            require(process.poll() is None, f'Test daemon exited; inspect root-only logs in {logdir}.')
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=.2):
                    return
            except OSError:
                time.sleep(.1)
        raise RuntimeError(f'Port {port} did not become ready; inspect {logdir}.')

    def connect(tls=True):
        client = LocalSMTP(HOST, 1587, timeout=60)
        client.ehlo()
        if tls:
            context = ssl.create_default_context(cafile=str(CONFIG / 'cert.pem'))
            client.starttls(context=context)
            client.ehlo()
        return client

    def rejection(client, sender):
        code, _ = client.mail(sender)
        if code < 400:
            code, _ = client.rcpt('capture@outside.example')
        require(500 <= code < 600, f'Expected permanent rejection, received {code}.')

    def set_temporary(name, value):
        explicit = subprocess.check_output(['/usr/sbin/postconf', '-c', str(CONFIG), '-n'], text=True)
        current = dict(line.split(' = ', 1) for line in explicit.splitlines() if ' = ' in line)
        # Empty explicit values are rendered as "name =" by postconf.
        for line in explicit.splitlines():
            if line.endswith(' ='):
                current[line[:-2]] = ''
        restore.setdefault(name, current.get(name))
        subprocess.run(['/usr/sbin/postconf', '-c', str(CONFIG), '-e', f'{name} = {value}'], check=True)

    def header_checks():
        cases = [
            ('owned', [('From', 'pilot@hymecymeyseh.fun')], True),
            ('alias', [('From', 'alias@hymecymeyseh.fun')], True),
            ('foreign', [('From', 'other@hymecymeyseh.fun')], False),
            ('unknown', [('From', 'missing@hymecymeyseh.fun')], False),
            ('missing', [], False),
            ('duplicate', [('From', 'pilot@hymecymeyseh.fun'), ('From', 'other@hymecymeyseh.fun')], False),
            ('malformed', [('From', '<pilot@hymecymeyseh.fun')], False),
            ('multiple', [('From', 'pilot@hymecymeyseh.fun, other@hymecymeyseh.fun')], False),
            ('sender', [('From', 'pilot@hymecymeyseh.fun'), ('Sender', 'other@hymecymeyseh.fun')], False),
            ('resent', [('From', 'pilot@hymecymeyseh.fun'), ('Resent-From', 'pilot@hymecymeyseh.fun')], False),
        ]
        for label, headers, accepted in cases:
            before = set(capture_dir.glob('*.json'))
            raw = ('\r\n'.join(f'{key}: {value}' for key, value in headers) +
                   f'\r\nSubject: private header test {label}\r\n\r\nSynthetic body.\r\n').lstrip('\r\n').encode()
            with connect() as client:
                client.login('pilot@hymecymeyseh.fun', credentials['pilot@hymecymeyseh.fun'])
                require(client.mail('pilot@hymecymeyseh.fun')[0] == 250, 'Test MAIL rejected.')
                require(client.rcpt('capture@outside.example')[0] == 250, 'Test RCPT rejected.')
                try:
                    code, _ = client.data(raw)
                except smtplib.SMTPDataError as error:
                    code = error.smtp_code
                require(code == (250 if accepted else 550), f'Unexpected acceptance state for {label}: {code}')
            after = set(capture_dir.glob('*.json'))
            require(len(after - before) == (1 if accepted else 0), f'Unexpected capture for {label}.')
            passed(f'Visible From policy: {label}.')

        # Confirm MIME bytes in the body survive the accepted capture path.
        message = EmailMessage(policy=policy.SMTP)
        message['From'] = 'pilot@hymecymeyseh.fun'
        message['To'] = 'capture@outside.example'
        message['Subject'] = 'Private MIME capture'
        message.set_content('Plain text.')
        message.add_alternative('<p>HTML preserved</p>', subtype='html')
        message.add_attachment(b'first attachment', maintype='application', subtype='octet-stream', filename='one.bin')
        message.add_attachment(b'second attachment', maintype='application', subtype='octet-stream', filename='two.bin')
        raw = message.as_bytes()
        before = set(capture_dir.glob('*.json'))
        with connect() as client:
            client.login('pilot@hymecymeyseh.fun', credentials['pilot@hymecymeyseh.fun'])
            require(client.sendmail('pilot@hymecymeyseh.fun', ['capture@outside.example'], raw) == {}, 'Capture send failed.')
        files = set(capture_dir.glob('*.json')) - before
        require(len(files) == 1, 'Expected exactly one MIME capture.')
        captured = json.loads(next(iter(files)).read_text())
        require(base64.b64decode(captured['body_base64']) == raw.split(b'\r\n\r\n', 1)[1], 'MIME body bytes changed.')
        passed('Authorized HTML and two attachments captured with exact MIME body bytes; no outbound delivery.')

        # Filter outage must defer delivery, never accept without verification.
        os.killpg(filter_process.pid, signal.SIGTERM)
        filter_process.wait(timeout=10)
        outage_raw = b'From: pilot@hymecymeyseh.fun\r\nSubject: outage\r\n\r\nTest.\r\n'
        before = set(capture_dir.glob('*.json'))
        try:
            with connect() as client:
                client.login('pilot@hymecymeyseh.fun', credentials['pilot@hymecymeyseh.fun'])
                client.sendmail('pilot@hymecymeyseh.fun', ['capture@outside.example'], outage_raw)
        except (smtplib.SMTPResponseException, smtplib.SMTPRecipientsRefused) as error:
            codes = ([item[0] for item in error.recipients.values()] if isinstance(error, smtplib.SMTPRecipientsRefused)
                     else [error.smtp_code])
            require(codes and all(400 <= code < 500 for code in codes), 'Outage did not temporarily defer.')
        else:
            raise RuntimeError('Message accepted with filter offline.')
        require(set(capture_dir.glob('*.json')) == before, 'Outage produced a capture.')
        passed('Filter outage defers mail instead of bypassing ownership checks.')

    try:
        if header_mode:
            rollback = CONFIG / ('main.cf.before-header-test-' + uuid.uuid4().hex)
            with rollback.open('xb') as output:
                output.write((CONFIG / 'main.cf').read_bytes())
                output.flush()
                os.fsync(output.fileno())
            print(f'Pilot configuration backup: {rollback}', flush=True)
            postfix = pwd.getpwnam('postfix')
            token = uuid.uuid4().hex
            capture_dir = STATE / ('header-capture-' + token)
            run_dir = Path('/run/mailbridge-submission-pilot') / ('filter-' + token)
            for directory in (capture_dir, run_dir):
                directory.mkdir(mode=0o700)
                os.chown(directory, postfix.pw_uid, postfix.pw_gid)
            owner_map = run_dir / 'owners'
            owner_map.write_text((CONFIG / 'sender_owners').read_text() +
                                 '\nalias@hymecymeyseh.fun pilot@hymecymeyseh.fun\n')
            owner_map.chmod(0o644)
            milter_socket = run_dir / 'from-filter.sock'
            filter_process = start([sys.executable, str(PROJECT / 'scripts/submission_from_filter.py'),
                                    '--socket', str(milter_socket), '--owners', str(owner_map),
                                    '--capture-dir', str(capture_dir), '--user', 'postfix'], 'from-filter.log')
            for _ in range(100):
                require(filter_process.poll() is None, 'Header filter exited during startup.')
                if milter_socket.exists():
                    break
                time.sleep(.1)
            else:
                raise RuntimeError('Header filter socket was not created.')
            set_temporary('smtpd_milters', f'unix:{milter_socket}')
            set_temporary('milter_protocol', '6')
            set_temporary('milter_default_action', 'tempfail')
            set_temporary('milter_mail_macros', 'i {auth_type} {auth_authen} {auth_author}')
            set_temporary('smtpd_sender_login_maps', f'texthash:{owner_map}')
            # Do not let cleanup repair a missing or incomplete From before validation.
            set_temporary('local_header_rewrite_clients', '')
            set_temporary('always_add_missing_headers', 'no')
            set_temporary('smtpd_data_restrictions', '')
        dovecot = start(['/usr/sbin/dovecot', '-F', '-c', str(CONFIG / 'dovecot.conf')], 'dovecot.log')
        wait_port(1993, dovecot)
        master_dir = subprocess.check_output(['/usr/sbin/postconf', '-h', 'daemon_directory'], text=True).strip()
        master = start([str(Path(master_dir) / 'master'), '-d', '-c', str(CONFIG)], 'postfix-master.log')
        wait_port(1587, master)
        passed('Disposable Dovecot and Postfix started on loopback.')
        with connect(tls=False) as client:
            require(not client.has_extn('auth'), 'AUTH advertised before TLS.')
            code, _ = client.docmd('AUTH', 'PLAIN AA==')
            require(500 <= code < 600, 'AUTH accepted before TLS.')
        passed('AUTH hidden and rejected before TLS.')
        with connect() as client:
            require(client.has_extn('auth'), 'AUTH missing after TLS.')
            rejection(client, 'pilot@hymecymeyseh.fun')
        passed('Certificate and hostname verified; unauthenticated localhost relay denied.')
        for user, password in [('pilot@hymecymeyseh.fun', 'deliberately-wrong'),
                               ('missing@hymecymeyseh.fun', 'deliberately-wrong')]:
            with connect() as client:
                try:
                    client.login(user, password)
                except smtplib.SMTPAuthenticationError as error:
                    require(error.smtp_code == 535, f'Unexpected login rejection: {error.smtp_code}.')
                else:
                    raise RuntimeError('Invalid account/password accepted.')
        passed('Wrong password and unknown account rejected.')
        for user, password in credentials.items():
            with connect() as client:
                client.login(user, password)
                passed(f'{user}: valid login accepted.')
                other = next(account for account in credentials if account != user)
                for sender in (other, 'missing@hymecymeyseh.fun'):
                    client.rset()
                    rejection(client, sender)
                passed(f'{user}: cross-account and unknown senders rejected.')
                client.rset()
                require(client.mail(user)[0] == 250, 'Authorized MAIL FROM rejected.')
                require(client.rcpt('capture@outside.example')[0] == 250, 'Authorized RCPT rejected.')
                if not header_mode:
                    code, _ = client.docmd('DATA')
                    require(500 <= code < 600, 'DATA guard failed.')
        passed('Both accounts authenticate; cross-account and unknown senders rejected.')
        if header_mode:
            header_checks()
        else:
            passed('Authorized envelopes accepted; DATA blocked without transmitting any message.')
    except BaseException as error:
        report = f'FAIL: {type(error).__name__}: {error}'
        print(report, flush=True)
    finally:
        for process in reversed(processes):
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        for process in reversed(processes):
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=5)
        for handle in handles:
            handle.close()
        for name, value in restore.items():
            arguments = ['-X', name] if value is None else ['-e', f'{name} = {value}']
            subprocess.run(['/usr/sbin/postconf', '-c', str(CONFIG), *arguments], check=True)
        require(postconf('smtpd_data_restrictions') == 'reject', 'DATA guard restoration failed.')
        if header_mode:
            passed('Pilot DATA block and original filter settings restored.')
        for port in (1587, 1993):
            with socket.socket() as probe:
                probe.settimeout(.5)
                if probe.connect_ex(('127.0.0.1', port)) == 0:
                    report = f'FAIL: test listener still present on {port}; inspect immediately.'
        if report is None:
            passed('Test listeners stopped.')
        limitation = ('Production delivery, trusted public TLS, and external connectivity remain untested.' if header_mode
                      else 'Visible From-header enforcement and successful delivery remain untested.')
        content = '\n'.join(checks + ([report] if report else []) + [limitation]) + '\n'
        fd = os.open(result_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
        with os.fdopen(fd, 'w') as stream:
            stream.write(content)
            os.fchmod(stream.fileno(), 0o644)
        print(f'Result: {result_path}', flush=True)
    if report:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
