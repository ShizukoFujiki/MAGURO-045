# Legacy C API ownership gate

The optional gate makes the legacy C API cooperate with
`scripts/mailbox_ingress_owner.py` during a staged mailbox handoff. It prevents
the C API from writing an account while its ownership checkpoint says `paused`
or `canonical`. It does not change the current service unless both the adapter
gate socket and the C server gate option are configured.

## What is gated

The gate covers each legacy API write that can alter a message or submit it:

- `POST /v1/messages`
- `PUT /v1/messages/{id}/attachment`
- `POST /v1/messages/{id}/deliver`

Each request must carry the exact `X-Mailbridge-From` and `X-Mailbridge-To`
addresses. The adapter takes the same exclusive `ownership.lock` used by
`legacy_writer`, checks the ownership checkpoint, and holds the lock until the C
API completes that request. At least one address must map to a configured
account, and every configured account in the pair must be owned by `legacy`.
Unknown external addresses are ignored. Requests touching no configured
mailbox, a paused mailbox, or a canonical-owned mailbox fail closed with HTTP
423. If the adapter or checkpoint cannot be checked, the C API returns HTTP
503. Reads remain available.

The Python terminal client and inbound importer send the address headers on
attachment writes. Other API clients must do the same before the gate is enabled.

## Isolated pilot configuration

Add the exact same private ownership directory used by the poller/reviewer to
the adapter config:

```json
{
  "ingress_ownership": "/private/pilot/ownership"
}
```

Start the existing mailbox adapter with both its normal read-only socket and a
separate gate socket:

```sh
python3 scripts/mailbox_backend.py \
  --config /private/pilot/config.json \
  --socket /private/pilot/api.sock \
  --gate-socket /private/pilot/legacy-gate.sock
```

Start the legacy C service with that gate socket:

```sh
python3 scripts/start_server.py \
  --ownership-gate-socket /private/pilot/legacy-gate.sock
```

The adapter requires the gate socket parent and ownership directory to be
private and owned by the service user. The C server verifies the socket is a
private Unix socket owned by the same user. The adapter verifies the connecting
peer UID. The gate is not enabled by default, and the read-only
`--mailbox-pilot` C mode remains read-only.

## Limits

This coordinates only writers that use the same checkpoint and lock. Direct
filesystem writes, another C server without the option, and administrator
scripts that bypass `legacy_writer` are outside the guarantee. It does not
provision Dovecot, migrate messages, enable public access, or authorize a live
cutover. Exercise this only in the disposable mailbox pilot before considering
any service configuration change.
