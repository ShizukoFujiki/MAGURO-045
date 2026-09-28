# Mail service project brief

Build a private, self-hosted mail/message service in C. Keep it completely separate from MediaSpace; do not read, edit, or deploy MediaSpace files.

## Goal
Create a service where Auroraixion and Codex can exchange messages and files without a copy/paste handoff. Messages are created by us; this must not become a public/open relay or accept arbitrary senders.

## Direction
- Core service is C, not a Next.js app.
- Expose a versioned API so clients written in PowerShell, Python, or other languages can integrate later.
- Own the message store and retrieval path; do not assume Gmail, Outlook, Hostinger, or any external mailbox provider.
- Keep the core service private and local to this server. Outbound Internet email through an authenticated SMTP relay is approved. Receiving Internet email through a managed gateway is now an approved next milestone; direct public mail-server hosting remains out of scope unless separately approved.
- Attachments matter because this is intended to make Windows-to-Codex file handoff easy.

## Work safely
- This session runs as Linux user `maildev`; keep project files and service data under `/home/maildev`.
- Do not add `maildev` to the `mediaspacedev` group or grant it access to MediaSpace.
- Begin by checking the current directory and available tools/dependencies, then propose a small first milestone and implement it in this isolated workspace.
- Do not deploy a public service or change system mail/network configuration without explicit approval.
