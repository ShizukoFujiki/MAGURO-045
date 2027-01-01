#!/usr/bin/env python3
"""Exercise installed Dovecot 2.4 packages locally; no live mail or system changes."""
import argparse
import base64
from contextlib import contextmanager
import fcntl
import grp
import hashlib
import imaplib
import os
from pathlib import Path
import pwd
import secrets
import shutil
import signal
import smtplib
import socket
import ssl
import subprocess
import tempfile
import time
from email.message import EmailMessage
from email import policy
from mailbox_delivery import deliver, private_file
from mailbox_ingress_owner import locked, read as read_ownership, restore_paused
from mailbox_reconcile import reconcile
from mailbox_api_pilot import exercise as exercise_mailbox_api

ROOT = Path('/')

def authenticate_submission(path, username, password):
    """Exercise the Dovecot auth-client protocol used by Postfix SASL."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(15)
        sock.connect(str(path))
        with sock.makefile('rwb') as stream:
            stream.write(f'VERSION\t1\t0\nCPID\t{os.getpid()}\n'.encode())
            stream.flush()
            mechanisms = set()
            for _ in range(30):
                fields = stream.readline(4096).decode().rstrip('\n').split('\t')
                if fields[0] == 'MECH':
                    mechanisms.add(fields[1])
                if fields[0] == 'DONE':
                    break
            else:
                raise RuntimeError('Authentication handshake did not complete')
            assert 'PLAIN' in mechanisms, 'PLAIN mechanism unavailable'
            response = base64.b64encode(f'\0{username}\0{password}'.encode()).decode()
            stream.write(f'AUTH\t1\tPLAIN\tservice=smtp\tsecured\tresp={response}\n'.encode())
            stream.flush()
            fields = stream.readline(4096).decode().rstrip('\n').split('\t')
            assert fields[:2] in (['OK', '1'], ['FAIL', '1']), 'Unexpected authentication response'
            if fields[0] == 'OK':
                assert f'user={username}' in fields, 'Authenticated identity changed'
            return fields[0] == 'OK'

def main():
    global ROOT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--extracted-root', type=Path, help='Use extracted packages instead of installed system packages')
    parser.add_argument('--migration-rehearsal', action='store_true',
                        help='Also exercise synthetic inventory/replay and paired stopped-service restore')
    parser.add_argument('--history-pilot', action='store_true')
    parser.add_argument('--historical-replay', action='store_true', help='Verify historical APPEND and paired restore within synthetic manifest rehearsal')
    parser.add_argument('--local-export-rehearsal', action='store_true')
    parser.add_argument('--canonical-ingress-pilot', action='store_true')
    args = parser.parse_args()
    if args.canonical_ingress_pilot and (args.local_export_rehearsal or args.migration_rehearsal or args.history_pilot):
        parser.error('Run canonical ingress pilot separately')
    if args.local_export_rehearsal and (args.migration_rehearsal or args.history_pilot):
        parser.error('Run the local-export rehearsal separately')
    if args.historical_replay and not args.migration_rehearsal:
        parser.error('--historical-replay requires --migration-rehearsal')
    if args.extracted_root:
        ROOT = args.extracted_root.resolve()
    account = pwd.getpwuid(os.getuid()).pw_name
    env = dict(os.environ)
    env['LD_LIBRARY_PATH'] = f'{ROOT}/usr/lib/dovecot:{ROOT}/usr/lib/x86_64-linux-gnu'
    # Dovecot adds nested Unix sockets beneath base_dir. Keep this path short
    # regardless of checkout depth or TMPDIR; TemporaryDirectory creates it
    # privately (0700), and the existing bubblewrap bind exposes it to the pilot.
    with tempfile.TemporaryDirectory(prefix='mb-dovecot-', dir='/tmp') as temp:
        base = Path(temp)
        (base / 'run').mkdir()
        (base / 'state').mkdir()
        password = secrets.token_urlsafe(32)
        other_password = secrets.token_urlsafe(32)
        users = base / 'users'
        pilot_user = 'pilot@hymecymeyseh.fun'
        other_user = 'other@hymecymeyseh.fun'
        def password_entry(username, cleartext):
            digest = base64.b64encode(hashlib.sha512(cleartext.encode()).digest()).decode()
            home = base / 'mail' / username.split('@', 1)[0]
            return f'{username}:{{SHA512}}{digest}:{os.getuid()}:{os.getgid()}::{home}::\n'
        pilot_entry = password_entry(pilot_user, password)
        other_entry = password_entry(other_user, other_password)
        users.write_text(pilot_entry + other_entry)
        users.chmod(0o600)
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1',
                        '-subj','/CN=postoffice.hymecymeyseh.fun',
                        '-addext','subjectAltName=DNS:postoffice.hymecymeyseh.fun',
                        '-keyout',str(base/'key.pem'),'-out',str(base/'cert.pem')],check=True,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        def port():
            with socket.socket() as sock:
                sock.bind(('127.0.0.1',0))
                return sock.getsockname()[1]
        imap_port, lmtp_port = port(), port()
        config = base / 'dovecot.conf'
        config.write_text(f'''dovecot_config_version = 2.4.2
dovecot_storage_version = 2.4.2
protocols = imap lmtp
import_environment {{
 LD_LIBRARY_PATH = {env["LD_LIBRARY_PATH"]}
}}
listen = 127.0.0.1
base_dir = {base}/run
state_dir = {base}/state
libexec_dir = {ROOT}/usr/lib/dovecot
mail_plugin_dir = {ROOT}/usr/lib/dovecot/modules
default_internal_user = {account}
default_login_user = {account}
default_internal_group = {grp.getgrgid(os.getgid()).gr_name}
first_valid_uid = {os.getuid()}
log_path = {base}/dovecot.log
ssl = required
ssl_server_cert_file = {base}/cert.pem
ssl_server_key_file = {base}/key.pem
auth_mechanisms = plain login
passdb passwd-file {{
 passwd_file_path = {users}
}}
userdb passwd-file {{
 passwd_file_path = {users}
}}
mail_driver = maildir
mail_path = %{{home}}/Maildir
namespace inbox {{
 inbox = yes
 separator = /
 mailbox Sent {{
  auto = subscribe
  special_use = \\Sent
 }}
 mailbox Junk {{
  auto = subscribe
  special_use = \\Junk
 }}
}}
service anvil {{
 chroot =
}}
service imap-login {{
 chroot =
 inet_listener imap {{
  port = 0
 }}
 inet_listener imaps {{
  port = {imap_port}
  ssl = yes
 }}
}}
service lmtp {{
 chroot =
 inet_listener lmtp {{
  port = {lmtp_port}
 }}
}}
service auth {{
 unix_listener submission-auth {{
  mode = 0600
 }}
 unix_listener auth-userdb {{
  mode = 0600
 }}
}}
''')
        subprocess.run([str(ROOT/'usr/bin/doveconf'),'-c',str(config),'-n'],env=env,check=True,stdout=subprocess.DEVNULL)
        proc = subprocess.Popen(['bwrap','--ro-bind','/','/','--setenv','LD_LIBRARY_PATH',env['LD_LIBRARY_PATH'],'--tmpfs','/tmp','--dev','/dev','--proc','/proc','--tmpfs','/usr/lib','--ro-bind','/usr/lib/x86_64-linux-gnu','/usr/lib/x86_64-linux-gnu','--ro-bind',str(ROOT/'usr/lib/dovecot'),'/usr/lib/dovecot','--tmpfs','/usr/lib/dovecot/modules/settings','--bind',str(base),str(base),str(ROOT/'usr/bin/doveconf'),'-c',str(config),'-F','--',str(ROOT/'usr/sbin/dovecot'),'-F','-c',str(config)],env=env,
                                stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        def stop():
            pidfile = base / 'run/master.pid'
            if pidfile.exists():
                try:
                    os.kill(int(pidfile.read_text().strip()), signal.SIGTERM)
                except ProcessLookupError:
                    pass
            elif proc.poll() is None:
                proc.terminate()
            try:
                proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                raise RuntimeError('Pilot did not stop cleanly; checkpoint refused')

        def ready():
            for _ in range(100):
                if proc.poll() is not None:
                    raise RuntimeError(proc.stderr.read().decode() + ((base/'dovecot.log').read_text() if (base/'dovecot.log').exists() else ''))
                try:
                    with socket.create_connection(('127.0.0.1',imap_port),timeout=.2):
                        break
                except OSError:
                    time.sleep(.1)
            else:
                raise RuntimeError('Pilot failed to open its IMAP listener')

        def restart():
            nonlocal proc
            proc = subprocess.Popen(proc.args, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            ready()

        def checkpoint(journal):
            # All paths are created by this disposable harness, never supplied
            # by a production configuration or a command-line backup argument.
            assert journal == base / 'migration-journal'
            saved = base / 'migration-checkpoint'
            saved.mkdir(mode=0o700)
            stop()
            try:
                shutil.copytree(base / 'mail', saved / 'mail')
                shutil.copytree(journal, saved / 'journal')
            finally:
                restart()

            def restore():
                stop()
                try:
                    shutil.rmtree(base / 'mail')
                    shutil.copytree(saved / 'mail', base / 'mail')
                    shutil.rmtree(journal)
                    shutil.copytree(saved / 'journal', journal)
                finally:
                    restart()
            return restore

        @contextmanager
        def spool_gate(spool):
            fd = private_file(spool / '.poll.lock')
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                yield
            finally:
                os.close(fd)

        ingress_checkpoints = 0

        def ingress_checkpoint(journal, ownership, spool):
            nonlocal ingress_checkpoints
            ingress_checkpoints += 1
            # Fixed generated fixture paths only; never a real restore CLI.
            assert journal == base / 'canonical-ingress-journal'
            assert ownership == base / 'ingress-owner' and spool == base / 'ingress-spool'
            saved = base / ('ingress-checkpoint-' + str(ingress_checkpoints))
            saved.mkdir(mode=0o700)
            with spool_gate(spool), locked(ownership) as fd:
                snapshot = read_ownership(fd)
                assert all(s['owner'] == 'paused' for s in snapshot['accounts'].values())
                stop()
                try:
                    shutil.copytree(base / 'mail', saved / 'mail')
                    shutil.copytree(journal, saved / 'journal')
                    shutil.copytree(spool, saved / 'spool', ignore=shutil.ignore_patterns('.poll.lock'))
                finally:
                    restart()

            def restore():
                with spool_gate(spool):
                    with locked(ownership) as fd:
                        current = read_ownership(fd)
                    def restore_data():
                        stop()
                        try:
                            shutil.rmtree(base / 'mail')
                            shutil.copytree(saved / 'mail', base / 'mail')
                            shutil.rmtree(journal)
                            shutil.copytree(saved / 'journal', journal)
                            for path in spool.iterdir():
                                if path.name != '.poll.lock':
                                    assert path.is_file() and not path.is_symlink()
                                    path.unlink()
                            for path in (saved / 'spool').iterdir():
                                assert path.is_file() and not path.is_symlink()
                                shutil.copy2(path, spool / path.name)
                        finally:
                            restart()
                    return restore_paused(ownership, snapshot, current['generation'], restore_data)
            return restore

        try:
            ready()
            auth_socket = base / 'run/submission-auth'
            assert authenticate_submission(auth_socket, pilot_user, password)
            assert authenticate_submission(auth_socket, other_user, other_password)
            assert not authenticate_submission(auth_socket, pilot_user, other_password)
            assert not authenticate_submission(auth_socket, 'missing@hymecymeyseh.fun', password)

            # Exercise operator-managed account lifecycle using only this
            # disposable passwd-file and daemon. A restart ensures Dovecot
            # sees each credential or account-directory change.
            reset_password = secrets.token_urlsafe(32)
            pilot_entry = password_entry(pilot_user, reset_password)
            users.write_text(pilot_entry + other_entry)
            stop()
            restart()
            auth_socket = base / 'run/submission-auth'
            assert not authenticate_submission(auth_socket, pilot_user, password)
            assert authenticate_submission(auth_socket, pilot_user, reset_password)

            users.write_text(pilot_entry)
            stop()
            restart()
            auth_socket = base / 'run/submission-auth'
            assert not authenticate_submission(auth_socket, other_user, other_password)

            recovered_other_password = secrets.token_urlsafe(32)
            other_entry = password_entry(other_user, recovered_other_password)
            users.write_text(pilot_entry + other_entry)
            stop()
            restart()
            auth_socket = base / 'run/submission-auth'
            assert authenticate_submission(auth_socket, other_user, recovered_other_password)
            assert not authenticate_submission(auth_socket, other_user, other_password)
            password = reset_password
            other_password = recovered_other_password
            message = EmailMessage()
            message['From']='sender@example.com'
            message['To']='pilot@hymecymeyseh.fun'
            message['Subject']='HTML and two attachments pilot'
            message.set_content('Plain text preserved.')
            message.add_alternative('<html><body><a href="https://example.com/">Test link</a></body></html>',subtype='html')
            message.add_attachment(b'first screenshot bytes',maintype='application',subtype='octet-stream',filename='one.bin')
            message.add_attachment(b'second screenshot bytes',maintype='application',subtype='octet-stream',filename='two.bin')
            raw=message.as_bytes(policy=policy.SMTP)
            # Preserve the original MIME and journal final LMTP acceptance.
            # Reopening the same journal for retry must not create a second copy.
            receipt = deliver(base / 'delivery-journal', 'synthetic-pilot-1',
                              'sender@example.com', 'pilot@hymecymeyseh.fun', raw,
                              connect=lambda: smtplib.LMTP('127.0.0.1', lmtp_port, timeout=10))
            assert receipt['state'] == 'delivered'
            def no_resend():
                raise AssertionError('Delivered retry attempted a second LMTP send')
            assert deliver(base / 'delivery-journal', 'synthetic-pilot-1',
                           'sender@example.com', 'pilot@hymecymeyseh.fun', raw,
                           connect=no_resend) == receipt
            with smtplib.LMTP('127.0.0.1',lmtp_port,timeout=10) as delivery:
                delivery.mail('sender@example.com')
                refused=delivery.rcpt('missing@hymecymeyseh.fun')
                assert refused[0] >= 500, refused
            context=ssl.create_default_context(cafile=str(base/'cert.pem'))
            class LocalTLS(imaplib.IMAP4_SSL):
                def _create_socket(self, timeout):
                    sock=socket.create_connection(('127.0.0.1',self.port),timeout)
                    return self.ssl_context.wrap_socket(sock,server_hostname='postoffice.hymecymeyseh.fun')
            with LocalTLS('postoffice.hymecymeyseh.fun',imap_port,ssl_context=context,timeout=10) as client:
                try:
                    client.login('pilot@hymecymeyseh.fun','wrong-password')
                    raise AssertionError('Invalid password accepted')
                except imaplib.IMAP4.error:
                    pass
                client.login('pilot@hymecymeyseh.fun',password)
                assert client.select('INBOX')[1]==[b'1']
                status,data=client.fetch('1','(BODY.PEEK[])')
                assert status=='OK'
                received=next(item[1] for item in data if isinstance(item,tuple))
                assert received.endswith(raw), 'Original MIME changed'
                assert client.create('Projects')[0]=='OK'
                assert client.store('1','+FLAGS',r'(\Seen)')[0]=='OK'
                assert client.search(None,'SEEN')[1]==[b'1']
            with LocalTLS('postoffice.hymecymeyseh.fun',imap_port,ssl_context=context,timeout=10) as client:
                client.login('other@hymecymeyseh.fun',other_password)
                assert client.select('INBOX')[1]==[b'0'], 'Other account saw pilot mail'
            with LocalTLS('postoffice.hymecymeyseh.fun',imap_port,ssl_context=context,timeout=10) as client:
                client.login('pilot@hymecymeyseh.fun',password)
                client.select('INBOX')
                assert client.search(None,'SEEN')[1]==[b'1']
                assert any(b'Projects' in row for row in client.list()[1])
            # Simulate losing final acceptance after the mailbox actually stores
            # a second source. The adapter must leave its journal uncertain.
            class LostFinalReply:
                def __init__(self):
                    self.client = smtplib.LMTP('127.0.0.1', lmtp_port, timeout=10)
                def sendmail(self, sender, recipients, wire):
                    assert self.client.sendmail(sender, recipients, wire) == {}
                    raise smtplib.SMTPServerDisconnected('Simulated final acceptance loss')
                def close(self):
                    self.client.close()
            try:
                deliver(base / 'delivery-journal', 'synthetic-uncertain-2',
                        'sender@example.com', 'pilot@hymecymeyseh.fun', raw,
                        connect=LostFinalReply)
            except smtplib.SMTPServerDisconnected:
                pass
            else:
                raise AssertionError('Uncertain delivery unexpectedly returned success')

            def account_imap():
                client = LocalTLS('postoffice.hymecymeyseh.fun', imap_port,
                                  ssl_context=context, timeout=10)
                client.login('pilot@hymecymeyseh.fun', password)
                return client
            with account_imap() as client:
                assert client.select('INBOX')[1] == [b'2']
                result, uids = client.uid('SEARCH', None, 'ALL')
                assert result == 'OK'
                moved = uids[0].split()[-1]
                assert client.uid('COPY', moved, 'Projects')[0] == 'OK'
                assert client.uid('STORE', moved, '+FLAGS.SILENT', r'(\Deleted)')[0] == 'OK'
                assert client.expunge()[0] == 'OK'

            recovered = reconcile(base / 'delivery-journal', 'synthetic-uncertain-2',
                                  'pilot@hymecymeyseh.fun', account='pilot@hymecymeyseh.fun',
                                  connect=account_imap)
            assert recovered['state'] == 'delivered'
            assert 'Projects' in recovered['evidence']['mailbox']
            assert deliver(base / 'delivery-journal', 'synthetic-uncertain-2',
                           'sender@example.com', 'pilot@hymecymeyseh.fun', raw,
                           connect=no_resend)['state'] == 'delivered'
            with account_imap() as client:
                assert client.select('INBOX')[1] == [b'1']
                assert client.select('Projects')[1] == [b'1']
                assert client.search(None, 'UNSEEN')[1] == [b'1'], 'Recovery marked message read'
            print('PASS: disposable account create/reset/disable/re-enable, journaled LMTP delivery, duplicate-free retry, moved-folder recovery after simulated final-reply loss, unchanged read state, verified TLS, original MIME with HTML/two attachments, account isolation, and SASL authentication.')
            exercise_mailbox_api(base, {
                'host': 'postoffice.hymecymeyseh.fun', 'connect_host': '127.0.0.1',
                'port': imap_port, 'ca_file': str(base / 'cert.pem')}, base / 'delivery-journal',
                {'pilot@hymecymeyseh.fun': password,
                 'other@hymecymeyseh.fun': other_password}, raw)
            from mailbox_inspection_pilot import exercise as inspection_exercise
            inspection_exercise(base, connect=LocalTLS, port=imap_port, original=raw,
                                password=password, other_password=other_password)
            if args.migration_rehearsal or args.history_pilot or args.local_export_rehearsal or args.canonical_ingress_pilot:
                from mailbox_migration_rehearsal import exercise

                def migration_imap(address):
                    credentials = {'pilot@hymecymeyseh.fun': password,
                                   'other@hymecymeyseh.fun': other_password}
                    if address not in credentials:
                        raise ValueError('Only disposable pilot accounts are allowed')
                    client = LocalTLS('postoffice.hymecymeyseh.fun', imap_port,
                                      ssl_context=context, timeout=10)
                    try:
                        client.login(address, credentials[address])
                    except Exception:
                        client.shutdown()
                        raise
                    return client

                if args.canonical_ingress_pilot:
                    from mailbox_ingress_pilot import exercise as ingress_exercise
                    ingress_exercise(base, lmtp=lambda: smtplib.LMTP('127.0.0.1', lmtp_port, timeout=10),
                                     imap=migration_imap, password=password, imap_port=imap_port,
                                     lmtp_port=lmtp_port, checkpoint=ingress_checkpoint)
                if args.local_export_rehearsal:
                    from mailbox_local_rehearsal import exercise as local_exercise
                    local_exercise(base, imap=migration_imap, checkpoint=checkpoint)
                if args.history_pilot:
                    from mailbox_history_pilot import exercise as history_exercise
                    history_exercise(base, imap=migration_imap)
                if args.migration_rehearsal:
                    exercise(base, lmtp=lambda: smtplib.LMTP('127.0.0.1', lmtp_port, timeout=10),
                             imap=migration_imap, checkpoint=checkpoint, historical=args.historical_replay)
        except Exception:
            if (base/'dovecot.log').exists():
                print((base/'dovecot.log').read_text())
            raise
        finally:
            stop()

if __name__=='__main__':
    main()
