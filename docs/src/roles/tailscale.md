# tailscale

`units/tailscale.sh` skips Termux, where Android manages Tailscale. On other hosts it configures the resolved IPv6 stub and Tailscale forwarding/rp_filter sysctls, applies changed sysctls, and manages the resolver link when DNS acceptance is enabled and systemd-resolved is active. When `tailscale_accept_dns: false`, a connected host instead gets static DNS. These system changes require root or noninteractive `sudo -n`.

When already connected it sets the hostname, reconciles configured advertised routes, and configures the desktop operator and systray where applicable. When disconnected it installs Tailscale if needed, then joins via `units/tailscale-connect.py`. The helper reads the `tailscale-apikey` Bitwarden item's login password and passes it as `TS_OAUTH_CLIENT_SECRET` to `scripts/tailnet.py release NAME` before joining. Release removes offline matching names and numbered duplicates, not online devices, this device, or shared-in devices. Cleanup is best effort: failure produces a sanitized warning and joining is still attempted. The same credential is passed to Tailscale through a temporary private file that is removed afterwards, never in argv. An unlocked vault is needed for joining; a locked vault or `--no-secrets` produces `PARTIAL` and leaves the host disconnected.

Host variables include `tailscale_advertise_routes`, `tailscale_accept_dns`, `tailscale_operator`, and `tailscale_domain` (the domain also falls back to `group_vars/all.yml`). The shared unit library skips retired `matrix` and `telengana` before this unit changes anything; nothing on those hosts may be restarted.

Tailnet auditing, hostname release and OAuth credential setup are documented in [Tailnet hygiene](../tailnet.md).

## Resolver recovery

The unit repoints `/etc/resolv.conf` to the resolved stub when resolved is active and restarts resolved if the link changes. It does **not** restart `tailscaled`: doing so can disconnect a remote apply. A running daemon that previously selected another DNS manager may need to be restarted to detect the new layout. Arrange console or other independent access before restarting it, then check `journalctl -u tailscaled` for the selected DNS mode and `resolvectl status` for per-link upstreams. Test both a public name and a MagicDNS name through the system resolver. Do not use a public name against `100.100.100.100` as a pass/fail test: see below. See [Tailscale's Linux DNS guidance](https://tailscale.com/kb/1188/linux-dns) and [upstream issue 19062](https://github.com/tailscale/tailscale/issues/19062).

## "Can't reach the configured DNS servers"

This health warning with `dns: resolver: forward: no upstream resolvers set, returning SERVFAIL` in the log does not by itself mean that DNS is broken. The log line means that a query reached Tailscale's resolver (`100.100.100.100`) for a name that matches no configured route.

With systemd-resolved and no global nameserver in the tailnet, Tailscale takes only the tailnet's split domains. Public names go to the LAN resolver, and `100.100.100.100` has no upstream for them. Any program that sends it a public name directly, including `dig example.com @100.100.100.100` and `tailscale dns query example.com`, therefore gets SERVFAIL by design.

Tailscale before 1.100 also raised the health warning for such a query, and cleared it only when a later query matched a route that has an upstream. With MagicDNS alone there is no such route, so one stray query could leave the warning on. This is [upstream issue 19931](https://github.com/tailscale/tailscale/issues/19931). From 1.100 the query is still logged, but the warning is kept for upstreams that exist and do not answer.

To diagnose it without changing anything:

```bash
tailscale version --daemon      # the running daemon, not only the CLI; before 1.100?
tailscale dns status            # tailnet resolvers and split DNS routes
resolvectl status               # upstreams and domains of each link
resolvectl query example.com    # must answer through the LAN link
sudo tcpdump -lni tailscale0 'host 100.100.100.100 and port 53'   # the names sent to Tailscale
sudo resolvectl monitor         # queries that go through systemd-resolved
journalctl -u tailscaled -f     # match the time of the SERVFAIL lines
```

- **Names resolve, no global resolver is listed, and the daemon is older than 1.100:** the warning is the false positive above. Update Tailscale. Do not add a global nameserver to the tailnet to silence it: that changes DNS for every device.
- **A name in `tcpdump` but not in `resolvectl monitor`:** a program bypasses systemd-resolved and asks `100.100.100.100` directly. Fix that program's resolver setting.
- **`resolvectl status` shows `~.` on `tailscale0`, or public names fail:** this is a real fault. Continue with the resolver recovery above.
- **The warning stays on 1.100 or later:** an upstream is configured and does not answer. Check the resolvers that `tailscale dns status` lists.
