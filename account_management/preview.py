"""Read-only, synthetic preview of steps required to create a mail account."""
import argparse
import json
import sys

from account_management.address import validate_address


def creation_preview(address, allowed_domains, existing_addresses=()):
    normalized = validate_address(address, allowed_domains, existing_addresses)
    return {
        'operation': 'create_account',
        'address': normalized,
        'status': 'preview_only',
        'checks': [
            'Confirm domain ownership and reserved-name policy',
            'Check the authoritative account store for duplicates',
            'Provision mailbox and credentials using the approved backend',
            'Configure and verify inbound routing and sender authorization',
            'Verify authentication, account isolation and recovery',
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('address', help='Address to preview')
    parser.add_argument('--allow-domain', action='append', required=True,
                        help='Trusted pilot domain; may be supplied more than once')
    args = parser.parse_args(argv)
    try:
        result = creation_preview(args.address, args.allow_domain)
    except ValueError as exc:
        print(f'Cannot preview account: {exc}', file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
