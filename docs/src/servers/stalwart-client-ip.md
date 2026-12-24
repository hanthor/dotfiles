# Stalwart client IPs and auto-ban

Decision record for [#511](https://github.com/hanthor/dotfiles/issues/511), written
2026-12-24. **Nothing here is applied yet**, so #511 stays open until the steps in
[Rollout](#rollout) are done. Statements about Stalwart are from its v1.3.1 source and
[auto-ban documentation](https://stalw.art/docs/server/auto-ban/).

Stalwart is the identity provider at `https://id.reilly.asia`. It runs on bihar in
namespace `identity`. Its manifest is not on this branch: see
`home-k3s/bihar/stalwart.yaml` on `feat/bihar-life-stack`. Listeners, allowed IPs
and webhooks are in Stalwart's own registry, not in a manifest.

## Current trust model (2026-12-17)

| Path | Reaches Stalwart as | Client address that Stalwart sees |
|---|---|---|
| Public: spindle Caddy, PROXY v2, `tailscale serve --tcp=8446` | listener `http-proxy`, 8081 | the real one, from the PROXY header |
| Tailnet: `tailscale serve --https=8445` | listener `http`, 8080 | the node gateway, `10.42.0.1` |
| Tailnet: `id.home.reilly.asia` through the `home-proxy` pod | listener `http`, 8080 | the pod address of `home-proxy` |
| Kubelet probe | listener `http`, 8080 | the node gateway |

- `http-proxy` accepts PROXY headers from `10.42.0.0/16`. On such a connection
  Stalwart checks bans against the address in the header, not against the proxy.
- `AllowedIp 10.42.0.0/16` exempts all pods and the node gateway from bans **and from
  the HTTP rate limits**. It was added after a `portScanning` ban of `10.42.0.1`
  stopped sign-in for everyone and failed the kubelet probes.

What is wrong with this:

1. Password guessing from any tailnet device or pod is not limited or banned.
2. Any pod can send a false PROXY header to 8081. So can any tailnet device, through
   port 8446.
3. The kubelet and `tailscale serve` share one source address. While real clients use
   8080 through the gateway, no allowlist can separate them from the probe.

## Decision 1: check exposure with a script

[`scripts/stalwart-exposure-audit.sh`](https://github.com/hanthor/dotfiles/blob/master/scripts/stalwart-exposure-audit.sh)
is read-only. It looks for:

- NodePorts, host ports and other published objects in `identity`, and also in
  `home-proxy`, because its Caddy forwards to listener 8080.
- Firewalld zones that open 8080 or 8081 to a listener, or forward a port to
  Stalwart. It reads ports, services, protocols, source ports and rich rules.
- Tailscale Funnel.

```bash
# on bihar
sudo scripts/stalwart-exposure-audit.sh --only host
# on a machine with the cluster's kubeconfig (bihar is only an agent)
scripts/stalwart-exposure-audit.sh --only cluster --context karnataka-k3s
# on the LAN of bihar, with Tailscale off: both must fail
nc -zvw3 <bihar LAN IP> 8080; nc -zvw3 <bihar LAN IP> 8081
```

Exit status 0 is a pass, 1 is an exposure, and 3 means that it could not check. Read
each `NOTE` line also: it shows an open port with no listener, or a forward to another
host.
Do not use firewalld alone as proof: kube-proxy handles a NodePort before the
firewalld input rules.

## Decision 2: PROXY protocol on the tailnet path

| Option | Result |
|---|---|
| Keep the current setup | Simple, and no self-ban. The three faults above stay. |
| **Caddy on bihar with PROXY protocol (chosen)** | Real tailnet addresses in logs, rate limits and bans. One more hop must be correct. |
| `Http.clientIpSource` from a forwarding header | Rejected: it is one setting for all HTTP listeners, and 8080 would believe a header from any pod. |

The Caddy for `*.home.reilly.asia` is the `home-proxy` pod. **`proxy_protocol v2` on
its upstream is not sufficient.** Tailscale runs there in userspace mode, so Caddy
sees each client as `127.0.0.1`, and Stalwart never bans loopback. Tailscale must
send the address to Caddy first:

1. In the `tailscale` container, set `TS_SERVE_CONFIG` to a file with this content.
   The Tailscale version must support `ProxyProtocol` (v1.106.8 does).

   ```json
   {"TCP": {"443": {"TCPForward": "127.0.0.1:443", "ProxyProtocol": 2}}}
   ```

2. In the Caddyfile, accept the header from loopback only, and send it to Stalwart:

   ```
   {
     servers :443 {
       listener_wrappers {
         proxy_protocol {
           allow 127.0.0.1/32
         }
         tls
       }
     }
   }
   # in the *.home.reilly.asia site
   handle @id {
     reverse_proxy stalwart.identity.svc:8081 {
       transport http {
         proxy_protocol v2
       }
     }
   }
   ```

   Merge this with the global `servers` block that is there now, whose
   `trusted_proxies` the `:8448` server for `mcp.reilly.asia` still uses.

3. Replace the fallback on 8445, which goes to 8080, with one that sends the header:

   ```bash
   sudo tailscale serve --https=8445 off
   sudo tailscale serve --bg --tls-terminated-tcp=8445 --proxy-protocol=2 tcp://<stalwart ClusterIP>:8081
   ```

After this, only the kubelet uses 8080.

### Narrowed allowlist

Replace `AllowedIp 10.42.0.0/16` with **one `/32`: the kubelet probe source**. That is
the `cni0` address of the node that runs Stalwart. Do not copy `10.42.0.1` from
above: bihar joined karnataka's cluster on 2026-12-19, and each node has its own pod
range. Read it on bihar:

```bash
ip -4 -o addr show cni0
```

- The proxies need no entry. Do not put them in `SystemSettings.proxyTrustedNetworks`:
  that list applies to all listeners and exempts its members from bans.
- Keep the trusted range of `http-proxy` at `10.42.0.0/16`, because pod addresses
  change. Restrict who can connect with a NetworkPolicy instead: allow 8081 from
  namespace `home-proxy`, and 8080 from no pod. Test the probe and port 8446 after it,
  because both come from the node itself.
- Limit port 8446 on bihar to spindle in the tailnet policy. Without this, any tailnet
  device can still send a false header.

## Decision 3: alert on each ban

Stalwart's own `Alert` object needs an Enterprise license, so use a `WebHook`.

| | |
|---|---|
| Trigger | `security.scan-ban`, `security.authentication-ban`, `security.abuse-ban`, `security.loiter-ban` |
| Threshold | One event. The default limits (for example 100 failed sign-ins per day) are already the threshold. |
| Priority | 5 (urgent) if the address is internal: `10.42.0.0/16`, or the tailnet ranges `100.64.0.0/10` and `fd7a:115c:a1e0::/48`. Otherwise 2 (low), because public scanners are banned routinely. |
| Destination | The fleet's ntfy topic: Bitwarden item `ntfy-topic`, as for [`notify-failure`](../roles/systemd.md) |
| Delay | Seconds: `throttle` is 1 s. |

Leave out `security.ip-blocked`: it fires on every refused connection.

The webhook object, with the topic filled in out of band and **never in git**. ntfy
[templates](https://docs.ntfy.sh/publish/#message-templating) make the message, so
no relay is necessary:

```json
{
  "url": "https://ntfy.sh/<topic>",
  "eventsPolicy": "include",
  "events": {
    "security.scan-ban": true,
    "security.authentication-ban": true,
    "security.abuse-ban": true,
    "security.loiter-ban": true
  },
  "httpHeaders": {
    "X-Template": "yes",
    "X-Title": "Stalwart auto-ban",
    "X-Message": "{{range .events}}{{.type}} {{end}}- see BlockedIp in Stalwart",
    "X-Priority": "{{$p := 2}}{{range .events}}{{$ip := toString .data.remoteIp}}{{if regexMatch \"^(10[.]42[.]|100[.](6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])[.]|fd7a:115c:a1e0:)\" $ip}}{{$p = 5}}{{end}}{{end}}{{$p}}"
  }
}
```

The message shows no address, because an ntfy topic can be guessed. But the ntfy
server does receive the full event, with the banned address. If that is not
acceptable, put a relay in the cluster that sends only the message.

A webhook is not a health check. If Stalwart itself is down, no event is sent.

## Rollout

Personal services are applied by Flux from the private `hanthor/home-cluster`. Make
manifest changes there, not with `kubectl apply`. Keep this order: **if you narrow the
allowlist before step 3 works, a ban of the gateway can stop sign-in for everyone
again.**

1. Run the audit (decision 1).
2. Create the webhook, then test it. Post a sample event to the topic with the same
   headers for each address. `10.42.0.1` and `100.103.44.48` must give priority 5.
   `203.0.113.9` and `100.20.0.1` (public, although it starts with `100.`) must give 2.
3. Change `home-proxy` and the 8445 fallback. Sign in through
   `id.home.reilly.asia`, and make sure that Stalwart logs the `100.x` address of your
   device on listener `http-proxy`.
4. Add the kubelet `/32` to `AllowedIp`. Then remove `10.42.0.0/16`, and run the
   `ReloadSettings` action.
5. Apply the NetworkPolicy and the tailnet policy. Make sure that the pod stays
   `Ready` and that public sign-in works.

To roll back, add `AllowedIp 10.42.0.0/16` again and run `ReloadSettings`. If you are
locked out, use `kubectl -n identity port-forward`: loopback is never banned. Delete the
`BlockedIp` entry there, then run `ReloadBlockedIps`.
