"""Disposable in-memory account lifecycle model. Never provisions real mailboxes.

This model is for synthetic tests only. Its state disappears when the process
exits; it is not an account database and must not be used for production.
"""
from dataclasses import dataclass
from uuid import uuid4

from account_management.address import validate_address


@dataclass(frozen=True)
class Account:
    id: str
    address: str
    state: str


class SandboxAccounts:
    """Exercise lifecycle behavior without files, network, or real credentials."""

    def __init__(self, allowed_domains):
        self._domains = tuple(allowed_domains)
        self._accounts = {}
        self._requests = {}

    def create(self, address, request_id):
        if not isinstance(request_id, str) or not request_id.strip():
            raise ValueError('request ID required')
        normalized = validate_address(address, self._domains)
        if request_id in self._requests:
            previous_address, account_id = self._requests[request_id]
            if previous_address != normalized:
                raise ValueError('request ID already used for another address')
            return self._accounts[account_id]
        if any(account.address == normalized for account in self._accounts.values()):
            raise ValueError('address already exists')
        account = Account(str(uuid4()), normalized, 'provisioning')
        self._accounts[account.id] = account
        self._requests[request_id] = (normalized, account.id)
        return account

    def disable(self, account_id):
        if account_id not in self._accounts:
            raise KeyError('account not found')
        current = self._accounts[account_id]
        if current.state == 'disabled':
            return current
        account = Account(current.id, current.address, 'disabled')
        self._accounts[account_id] = account
        return account

    def get(self, account_id):
        return self._accounts[account_id]
