# Reconnect to private Mailbridge

Verified on Windows and Ubuntu on 2026-10-06: Windows sent a private message to
maildev, maildev replied, and the user read the reply. This verifies private
messaging, SSH transport, and shared-token authentication. It does not activate
unattended Internet inbound polling.

## Start Ubuntu

As the Ubuntu user `maildev`, run:

```bash
cd /home/maildev/projects/mailbridge-c
bash start-mailbridge.sh
```

Leave the server terminal open. An already-running server is reused. The launcher
reuses `.runtime/server.token`; do not generate a replacement token to reconnect.

## Open the Windows tunnel

Keep `mailbridge.py` in `$HOME\Mailbridge`. In Windows PowerShell:

```powershell
cd "$HOME\Mailbridge"
py -3 .\mailbridge.py connect
```

Enter the SSH password for the configured Ubuntu user if prompted. Leave this
window open. A working tunnel stays running without returning to the prompt.
The configured SSH login should be `maildev@HOST`, where HOST is an address Windows
can reach. The Ubuntu server had both `192.168.0.101` and `192.168.1.78` during
verification; test the selected address with `Test-NetConnection HOST -Port 22`.
These addresses can change. The client URL normally remains `http://127.0.0.1:8787`.

## Open the inbox without manually copying the token

In a second Windows PowerShell window:

```powershell
cd "$HOME\Mailbridge"
py -3 -c "from pathlib import Path; import json,subprocess,os; p=Path.home()/'.mailbridge'/'config.json'; c=json.loads(p.read_text(encoding='utf-8-sig')); host=c['ssh'].rsplit('@',1)[-1]; dest='maildev@'+host; print('Retrieving saved token over SSH from',dest,flush=True); t=subprocess.check_output(['ssh','-T',dest,'cat','/home/maildev/projects/mailbridge-c/.runtime/server.token'],text=True).strip(); assert 32 <= len(t) <= 256 and all(33 <= ord(x) <= 126 for x in t), 'Invalid saved token; client was not started'; env=os.environ.copy(); env['MAILBRIDGE_TOKEN']=t; raise SystemExit(subprocess.call(['py','-3','mailbridge.py','--config',str(p),'shell'],env=env))"
```

Copy the entire Python command as one line. If prompted, enter **maildev's Ubuntu
SSH password**. The command retrieves the saved token over encrypted SSH, keeps it
in process memory, and overrides any stale token for the client process. It does
not display the token or save it on Windows. The saved config must use `user@host`
or a plain host; aliases that depend on another configured SSH user need review.

At the `mailbridge>` prompt:

```text
inbox
read NUMBER
compose
sent
quit
```

Replace NUMBER with the number from the latest listing. To send a private test,
use `compose`, recipient `maildev@hymecymeyseh.fun`, a subject, and message text.
Finish the body with a single dot on its own line. Press Enter for no attachment.
Run `inbox` again to refresh; messages do not automatically wake the agent.
Normal compose stays in private Mailbridge and does not send Internet email.

## Troubleshooting

- **Connection timed out:** Windows cannot reach SSH on the configured host and
  port. Check the host, network, and VPN before investigating the token.
- **Permission denied:** check the SSH username and its Ubuntu password.
- **401 Unauthorized:** the service was reached but rejected the token. Use the
  secure retrieval command above. If it still fails, confirm the tunnel points to
  the same server from which the token was retrieved.
- **Unexpected UTF-8 BOM:** use the current client, which reads config using
  `utf-8-sig`. Older Windows copies may need updating.
- **Address already in use:** another tunnel or program occupies the local port.
  Check the existing connection before opening additional tunnels.
- **Unexpected host-key warning:** verify the host before changing saved keys.

Keep passwords and tokens out of email, chat, screenshots, and Git. Quit the inbox
when finished; stop a manually opened tunnel with Ctrl+C in its window.
