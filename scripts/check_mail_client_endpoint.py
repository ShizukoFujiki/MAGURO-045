#!/usr/bin/env python3
"""Read-only public IMAPS and SMTP submission preflight; sends no mail."""
import argparse
import imaplib
import ipaddress
import json
import smtplib
import socket
import ssl
import sys


def dns_result(host):
    try:
        records = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        return {'ok': False, 'addresses': [], 'public_addresses': [],
                'error': type(exc).__name__}
    addresses = sorted({record[4][0].split('%', 1)[0] for record in records})
    public = []
    for value in addresses:
        try:
            if ipaddress.ip_address(value).is_global:
                public.append(value)
        except ValueError:
            continue
    return {'ok': bool(public), 'addresses': addresses,
            'public_addresses': public,
            'error': None if public else 'no globally routable address'}


def imaps_result(host, port, timeout):
    client = None
    try:
        client = imaplib.IMAP4_SSL(
            host, port, ssl_context=ssl.create_default_context(), timeout=timeout)
        capabilities = [cap.decode('ascii', 'replace') if isinstance(cap, bytes) else str(cap)
                        for cap in client.capabilities]
        auth = sorted(cap for cap in capabilities if cap.upper().startswith('AUTH='))
        password_auth = sorted({cap.split('=', 1)[1].upper() for cap in auth}
                               & {'PLAIN', 'LOGIN'})
        return {'ok': bool(password_auth), 'tls_verified': True,
                'auth_mechanisms_advertised': auth,
                'password_auth_advertised': password_auth,
                'error': None if password_auth else 'no PLAIN or LOGIN mechanism advertised'}
    except (OSError, ssl.SSLError, imaplib.IMAP4.error) as exc:
        return {'ok': False, 'tls_verified': False,
                'auth_mechanisms_advertised': [], 'password_auth_advertised': [],
                'error': type(exc).__name__}
    finally:
        if client is not None:
            try:
                client.logout()
            except (OSError, imaplib.IMAP4.error):
                pass


def smtp_result(host, port, timeout):
    client = smtplib.SMTP(timeout=timeout)
    tls_verified = False
    auth_before_tls = False
    try:
        code, _ = client.connect(host, port)
        if code != 220:
            return {'ok': False, 'tls_verified': False,
                    'auth_mechanisms_advertised': [], 'password_auth_advertised': [],
                    'auth_before_tls_advertised': False,
                    'error': 'unexpected SMTP greeting'}
        code, _ = client.ehlo()
        if code != 250 or not client.has_extn('starttls'):
            return {'ok': False, 'tls_verified': False,
                    'auth_mechanisms_advertised': [], 'password_auth_advertised': [],
                    'auth_before_tls_advertised': client.has_extn('auth'),
                    'error': 'STARTTLS not advertised'}
        auth_before_tls = client.has_extn('auth')
        code, _ = client.starttls(context=ssl.create_default_context())
        if code != 220:
            return {'ok': False, 'tls_verified': False,
                    'auth_mechanisms_advertised': [], 'password_auth_advertised': [],
                    'auth_before_tls_advertised': auth_before_tls,
                    'error': 'STARTTLS negotiation failed'}
        tls_verified = True
        code, _ = client.ehlo()
        auth = sorted(method.upper() for method in client.esmtp_features.get('auth', '').split())
        password_auth = sorted(set(auth) & {'PLAIN', 'LOGIN'})
        ok = code == 250 and bool(password_auth) and not auth_before_tls
        return {'ok': ok, 'tls_verified': tls_verified,
                'auth_mechanisms_advertised': auth,
                'password_auth_advertised': password_auth,
                'auth_before_tls_advertised': auth_before_tls,
                'error': (None if ok else
                          'AUTH advertised before STARTTLS' if auth_before_tls else
                          'no PLAIN or LOGIN mechanism advertised after STARTTLS')}
    except (OSError, ssl.SSLError, smtplib.SMTPException) as exc:
        return {'ok': False, 'tls_verified': tls_verified,
                'auth_mechanisms_advertised': [], 'password_auth_advertised': [],
                'auth_before_tls_advertised': auth_before_tls,
                'error': type(exc).__name__}
    finally:
        if client.sock is None:
            client.close()
        else:
            try:
                client.quit()
            except (OSError, smtplib.SMTPException):
                client.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('hostname', help='Owner-approved public mail hostname')
    parser.add_argument('--imaps-port', type=int, default=993)
    parser.add_argument('--submission-port', type=int, default=587)
    parser.add_argument('--timeout', type=float, default=8.0)
    parser.add_argument('--json', action='store_true', help='Print machine-readable JSON')
    args = parser.parse_args()
    if not args.hostname or any(c.isspace() for c in args.hostname):
        parser.error('hostname must be a single DNS name')
    for port in (args.imaps_port, args.submission_port):
        if not 1 <= port <= 65535:
            parser.error('ports must be between 1 and 65535')
    if not 0.1 <= args.timeout <= 60:
        parser.error('timeout must be between 0.1 and 60 seconds')
    try:
        host = args.hostname.rstrip('.').encode('idna').decode('ascii').lower()
    except UnicodeError:
        parser.error('hostname is not valid IDNA')
    if not host:
        parser.error('hostname must not be empty')

    result = {
        'hostname': host,
        'dns': dns_result(host),
        'imaps': imaps_result(host, args.imaps_port, args.timeout),
        'smtp_submission': smtp_result(host, args.submission_port, args.timeout),
        'credentials_used': False,
        'message_sent': False,
    }
    result['endpoint_preflight_passed'] = all(
        result[key]['ok'] for key in ('dns', 'imaps', 'smtp_submission'))
    if args.json:
        print(json.dumps(result, sort_keys=True, indent=2))
    else:
        print(f"Hostname: {host}")
        for key, label in (('dns', 'Public DNS'), ('imaps', 'IMAPS / TLS'),
                           ('smtp_submission', 'SMTP submission / STARTTLS')):
            item = result[key]
            state = 'PASS' if item['ok'] else 'BLOCKED'
            details = ', '.join(item.get('public_addresses',
                                        item.get('auth_mechanisms_advertised', [])))
            error = f" ({item['error']})" if item.get('error') else ''
            print(f'{label}: {state}{": " + details if details else ""}{error}')
        print('Credentials used: no; email sent: no')
        print('Endpoint preflight passed: ' + ('yes' if result['endpoint_preflight_passed'] else 'no'))
    return 0 if result['endpoint_preflight_passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
