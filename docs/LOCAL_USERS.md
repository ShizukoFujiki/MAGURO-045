# Shared Ubuntu mailboxes

This guide covers private Mailbridge messages for trusted Ubuntu login users.
The server listens on `127.0.0.1:8787`. Local users do not need an SSH tunnel or
to copy a token: the installed `mailbridge` command loads the shared token.
All enabled users can inspect all mailboxes and send as any mailbox. Mailbox
selection is a convenience filter, not an access restriction.

The launcher prefers a mode-0600 token copy at `~/.mailbridge/shared.token`, owned
by the login user. The installer provisions and refreshes these copies so Codex
sessions can read credentials within their own home workspace without `/etc`
access or a refreshed supplementary group. The group-readable system copy is
the fallback when no personal copy exists. A present unsafe or unreadable
personal copy fails closed. Symlinks are rejected.

After token rotation, rerun the installer to refresh every copy. Revoking access
requires rotating the token, excluding the revoked account from provisioning,
and removing its saved copy. These remain shared credentials with full access.
Codex sandbox permission for the localhost connection may still be required.

## Administrator installation

From an account with sudo rights on this Ubuntu server, run:

```bash
sudo bash /home/maildev/projects/mailbridge-c/scripts/install-local-access.sh
```

The `maildev` account was refused sudo during setup, so this step requires an
administrator. The command installs the client in `/usr/local/share/mailbridge`,
the launcher at `/usr/local/bin/mailbridge`, and a root-owned shared token copy
at `/etc/mailbridge/shared.token` readable by the `mailbridge` group. It adds
interactive accounts with UIDs 1000–65533 to that group. On this host these are
`auroraixion`, `mediaspacedev`, `maildev`, `winscpuser`, `seodev`, and `jellyfindev`.
System/service accounts are excluded. Review new accounts before rerunning.
Existing group memberships are retained. The private message store and original
token retain their existing permissions.

The script can be rerun after client updates or token rotation. It refreshes the
installed client and shared token copy; it does not start the server, create
Internet routing rules, or reset existing client configuration.

Each enabled user must log out and log in again to refresh group membership.
Check access with:

```bash
id
command -v mailbridge
mailbridge health
```

`id` should include `mailbridge`; health should report `status: ok`. Do not print
the shared token to check it.

## Start the server

As `maildev`, check the installed background server service:

```bash
cd /home/maildev/projects/mailbridge-c
systemctl --user status mailbridge-server.service
```

The enabled server service reuses the existing token and store. User lingering
allows it to start at boot and continue after logout. The access installer does
not itself configure this service.

## Know which inbox you are reading

Log in as your usual Ubuntu user and run:

```bash
mailbridge shell
```

On first use, the launcher creates a private configuration at
`~/.mailbridge/config.json`, defaulting to `USERNAME@hymecymeyseh.fun` and the local
server URL. It preserves existing configurations. The shell prints its mailbox
address and current inbox immediately. Run `inbox` again whenever you want to
check for new arrivals. No unread tracking, notifications, or automatic agent
wake-ups are provided.

To inspect a particular inbox without changing your saved configuration:

```bash
mailbridge --mailbox auroraixion@hymecymeyseh.fun shell
mailbridge --mailbox maildev@hymecymeyseh.fun inbox
mailbridge --mailbox mediaspacedev@hymecymeyseh.fun inbox
```

Replace the address with the mailbox you want. The override applies only to that
command or shell session. You can inspect every user's inbox this way.

## Search and read

At the `mailbridge>` prompt:

```text
inbox
search invoice
search "meeting tomorrow"
read 1
sent
all
```

Search defaults to the selected inbox. It matches a case-insensitive literal
phrase in sender/recipient addresses, decoded subject, attachment filename, or
message body. It does not inspect attachment contents. Multiword searches match
the words as one phrase. Every listing or search replaces the numbered results;
`read 1` refers to the first result of your most recent listing/search. Full
message IDs also work and remain stable.

From the Ubuntu command line:

```bash
mailbridge inbox
mailbridge search invoice
mailbridge --mailbox auroraixion@hymecymeyseh.fun search "meeting tomorrow"
mailbridge search invoice --folder sent
mailbridge search invoice --folder all
mailbridge read MESSAGE_ID
```

Separate command invocations do not retain result numbers; use the full ID printed
by the search when calling `read` outside the interactive shell.

## Send, reply, and manage attachments

At the interactive prompt, run `compose`. Enter the recipient's exact address,
subject, and body. Finish the body with a single dot on its own line. Supply one
attachment path, or press Enter for none. For example, send an internal message
to `seodev@hymecymeyseh.fun`; that user can retrieve it in their selected inbox.

```text
inbox
read 1
reply 1
download 1 "/home/YOUR_USERNAME/Downloads/received.txt"
sent
quit
```

Create the output directory first and replace YOUR_USERNAME with your login.
Downloads refuse to overwrite an existing file. One attachment per message is
supported when composing or sending. Received messages can contain up to 16
attachments; `read` lists them and `download` selects one by its 1-based number:

```sh
mailbridge download MESSAGE_ID /home/YOUR_USERNAME/Downloads/second.png --attachment 2
```

The first attachment is the default. Search does not open downloaded files or
execute their contents.
If an attachment upload fails, use the reported message ID with `attach` to retry
instead of creating a duplicate message. Deletion, folders, read/unread flags,
and composing a message with multiple attachments are not implemented.

Noninteractive equivalents:

```bash
mailbridge send seodev@hymecymeyseh.fun --subject 'Local test' --body 'Hello from Ubuntu'
mailbridge reply MESSAGE_ID --body 'Received, thank you'
mailbridge download MESSAGE_ID /home/YOUR_USERNAME/Downloads/received.txt
```

## Internet email is a separate workflow

Local mailbox labels do not create public email addresses. Currently the deployed
Cloudflare inbound routes are `maildev@hymecymeyseh.fun` and
`auroraixion@hymecymeyseh.fun`, `minamigessel@hymecymeyseh.fun`, and
`vilguinvyhypca@hymecymeyseh.fun`, `jellyfindev@hymecymeyseh.fun`, and
`claude@hymecymeyseh.fun`.

The additional Internet mailbox configuration includes
`mediaspacedev@hymecymeyseh.fun`, `devops@hymecymeyseh.fun`,
`seodev@hymecymeyseh.fun`, and `winscpuser@hymecymeyseh.fun`. Their Worker
routes, archive recipient checks, importer and acknowledgment validation must
be deployed together. The former `codex` address remains accepted for historical
archive recovery only; it has no active Internet receiving route.

`robinhood@hymecymeyseh.fun` is a receive-only alias for
`auroraixion@hymecymeyseh.fun`. The inbound archive retains `robinhood` as the
envelope recipient, while Mailbridge stores the message in Auroraixion's mailbox.
Sending as the alias is not enabled.

The Claude mailbox uses the existing shared access and automatic authenticated
inbound import policy. No separate Ubuntu login is needed. Open it with:

```bash
mailbridge --mailbox claude@hymecymeyseh.fun shell
```
Other Ubuntu mailbox names can receive private
Mailbridge messages immediately but need separately configured recipient routes
and reviewed import before they can receive Internet email. Internet arrivals
remain in the review/archive workflow until imported. The active timer imports eligible new AOL and eBay messages every five minutes.
Other senders, attachments, and historical messages remain for review. See [inbound automation](INBOUND_AUTOMATION.md).

Normal `compose`, `send`, and `reply` store private messages. Internet submission
is explicitly requested with `--internet`, requires a working relay and approved
sender identity, and should use your own test recipient first. For example:

```bash
mailbridge --mailbox maildev@hymecymeyseh.fun send YOUR_EXTERNAL_ADDRESS --subject 'Test' --body 'Test message' --internet
mailbridge delivery-status MESSAGE_ID
```

`queued` means local Postfix acceptance, not confirmed recipient delivery. Do not
blindly retry an attempted send; check the recorded state and administrator logs.

## Troubleshooting and upkeep

- Command missing: ask an administrator to run the installation step.
- Permission denied reading the shared token: log in again and check `id` for the
  mailbridge group. Do not make the original maildev token world-readable.
- Connection refused: start the server as maildev and check `mailbridge health`.
- 401 Unauthorized: ask an administrator to rerun the installer to refresh the
  shared token copy from the running server's saved token; verify the server uses
  that original token before rotating anything.
- Empty inbox: check the address shown by `mailbridge shell`; select the correct
  mailbox using `--mailbox`. Internet mail must first complete reviewed import.
- Unexpected saved URL: review `~/.mailbridge/config.json`. Local use needs
  `http://127.0.0.1:8787`; an old Windows tunnel port may be unsuitable locally.

To grant a newly created interactive login account access, rerun the installer
and have that user log in again. To remove group membership, an administrator
can run `sudo gpasswd -d USERNAME mailbridge`. That alone does not revoke a token
the user already copied; rotate the shared token and refresh its installed copy
if revocation is required. Keep token values and email contents out of the repo.
