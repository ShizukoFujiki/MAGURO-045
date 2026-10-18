# Direct mail-client access assessment

Observed 2026-10-13. Read-only host/network checks; no network or service configuration changed.

- Host LAN IPv4: 192.168.0.101/24; default gateway: 192.168.0.1.
- Outbound public IPv4 observed through api.ipify.org: 68.192.242.184. This does not prove inbound reachability or that the router owns that address.
- No globally routable IPv6 address observed on the LAN interface.
- mail.hymecymeyseh.fun returned no A or AAAA records during the initial check. The user selected postoffice.hymecymeyseh.fun as the intended server hostname; its DNS remains to be checked and configured.
- Domain MX records point to Cloudflare Email Routing. These can remain while client access is provisioned independently.
- Postfix 3.10.6 is installed and active, listening on loopback port 25.
- Dovecot core and IMAP packages are not installed. No listeners on ports 993 or 587.
- Existing Tailscale addresses are private connectivity, not evidence of direct public access.

## Next evidence required

Inspect the router WAN IPv4 and compare it to 68.192.242.184. If they differ, investigate upstream NAT/CGNAT or another router. Determine whether port forwarding is available and whether the ISP permits inbound TCP 993 and 587. Verify whether the public address is stable or needs DNS updates.

Prepare and validate authenticated mail services and TLS before exposing ports. Then reserve the LAN address, configure narrowly scoped forwarding/firewall rules, publish the mail hostname DNS, and test from an external network. Public reachability cannot currently be verified because the mail services and endpoint are not provisioned.

If direct forwarding is unavailable, evaluate a public TCP gateway or public server. No public deployment is authorized or performed by this assessment.

## Router replacement

The user reports a replacement router is pending delivery. Defer router forwarding configuration until that router is installed, then repeat LAN gateway/address and WAN checks. Server preparation can proceed independently.
