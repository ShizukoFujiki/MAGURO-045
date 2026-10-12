# Proposal: Install and update Mailbridge through APT

Status: Proposed. This document does not implement packaging or publish packages.

The primary product goal is now standard IMAP/SMTP mail-client access, described
in [the end-to-end mail-client proposal](MAIL_CLIENT_SUPPORT_PROPOSAL.md) and
PROJECT_BRIEF.md. The terminal package remains optional for agents/administrators.
The server package plan must accommodate the selected protocol services,
account provisioning, canonical mailbox storage and migration; APT installation
alone does not deliver the complete email experience.

## Problem and intended experience

Mailbridge currently needs repository files, installation helpers, and manual
client replacement. This makes it difficult to keep every user's client current
and to deliver fixes such as clickable email links consistently.

The proposed Ubuntu installation experience, after adding the Mailbridge APT
repository, is:

```bash
sudo apt update
sudo apt install mailbridge
```

Server operators would additionally install:

```bash
sudo apt install mailbridge-server
```

Subsequent releases would use the normal `sudo apt upgrade` workflow. Windows
would continue using a separately distributed client bundle; APT would serve
Ubuntu installations.

## Package split

| Package | Contents | Intended users |
| --- | --- | --- |
| `mailbridge` | Python terminal client, local launcher, command-line help and user documentation | Ubuntu users accessing a local server or connecting through an SSH tunnel |
| `mailbridge-server` | Compiled mailbox server, inbound processing tools, service/timer definitions and configuration templates | Operators hosting Mailbridge |

The client should be architecture-independent. The server's compiled binary
requires packages built for the supported CPU architectures. The first release
should target the Ubuntu version and architecture actually used by this server;
additional combinations require their own installation tests.

Package dependencies should cover the runtimes and tools actually needed by each
package. A client installation should not provision an email relay, Cloudflare
resources or a server. The server should use the existing configured Postfix relay
for optional outbound delivery; it should not overwrite host mail configuration.

## File layout and configuration

Use package-owned executable locations under `/usr/bin` and supporting files
under `/usr/share/mailbridge`. Put system service units in the distribution's
package-managed systemd unit directory. Keep administrator configuration under
`/etc/mailbridge` and service state under `/var/lib/mailbridge`.

User mailbox settings remain in `~/.mailbridge`. Configuration upgrades must
preserve administrator edits. Never include tokens, SMTP passwords, user mail,
private archives or this machine's live configuration in package payloads.

Fresh server setup should validate its settings and credentials before starting
inbound polling. Installing packages should not automatically enroll every login
account or publish external routes. Access must be provisioned explicitly for the
intended users. Existing trusted-group access can be retained during migration,
but the current shared-token design does not provide per-mailbox isolation.

## Service lifecycle and migration

The proposed server package would use a dedicated service account and system
services so operation does not depend on an interactive login or a user's systemd
manager. Define ownership, restrictive permissions, restart behavior, polling
timeouts and health reporting before enabling those services.

Existing installations use maildev-owned files and user services. Migration must
be an explicit, documented operation:

1. Check the existing server, configuration, data and installed client versions.
2. Back up configuration and message data with their permissions preserved.
3. Stop the existing poller and server to prevent two instances using the store.
4. Move or copy state to the new layout and validate ownership and credentials.
5. Start the packaged services and verify mailbox content, imports and outbound
   queue submission using the existing relay configuration.
6. Retain the backup and a documented path back to the previous services.

Do not silently migrate or delete mail in package installation scripts. Removal
should preserve message data; any data deletion must be a separate explicit
operator action. Define configuration-purge behavior before release.

## Distribution and releases

Start by building downloadable `.deb` artifacts attached to GitHub releases.
That makes the installation process reviewable before operating a repository:

```bash
sudo apt install ./mailbridge_VERSION_all.deb
```

Next, publish a signed APT repository with signed metadata and documented
repository setup. The repository requires a hosting location, a release-signing
key and a secure release workflow; a GitHub source commit alone does not make
`apt install mailbridge` discoverable. Configure a dedicated keyring and
repository-specific `signed-by` trust, with a documented key-rotation procedure.

Tag releases with consistent package versions. CI should build from a tagged,
reviewed source snapshot, inspect the package contents, and publish artifacts
only after required checks pass. Keep release-signing credentials out of source
control and package contents. Provide package checksums and supported Ubuntu
versions in the release notes.

## Validation before publishing packages

- Test client install, upgrade and removal on a clean supported Ubuntu machine.
- Test server setup and migration using isolated test mail and credentials.
- Verify configuration preservation, token permissions and message persistence
  across upgrades, service restarts and reboot.
- Verify that a routine authenticated email arrives without manual importing.
- Verify clickable URLs and explicit browser opening in supported terminals;
  SSH sessions must direct users to their own computer's browser.
- Verify that failed setup or upgrade leaves a recoverable installation.
- Check package payloads for secrets and unintended workstation/runtime files.
- Test APT signature verification and upgrades from the previous package release
  before exposing the repository to users.

## Suggested implementation stages

1. Agree on supported Ubuntu versions, the package split and migration behavior.
2. Build and test the client `.deb`; publish an initial GitHub release artifact.
3. Build and test the server `.deb` and explicit existing-installation migration.
4. Establish repository hosting, signing and CI release publication.
5. Pilot installation and upgrades on one client and a test server, then roll out
   to the remaining machines.

Success means users can install and update Mailbridge through APT, operators can
upgrade without losing settings or mail, and all clients receive the same fixes.
