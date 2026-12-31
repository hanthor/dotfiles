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
2. Any pod can send a false PROXY header to 8081. So can any tailnet device, and any
   pod on karnataka, through port 8446. A false `127.0.0.1` also gets around the
   [registration block](stalwart-dcr.md#what-the-block-leaves-open).
3. The kubelet and `tailscale serve` share one source address. While real clients use
   8080 through the gateway, no allowlist can separate them from the probe.

## Decision 1: check exposure with a script

[`scripts/stalwart-exposure-audit.sh`](https://github.com/hanthor/dotfiles/blob/master/scripts/stalwart-exposure-audit.sh)
is read-only. It looks for:

- NodePorts, host ports and other published objects in `identity`, and also in
  `home-proxy`, because its Caddy forwards to listener 8080.
- Firewalld zones that open 8080, 8081, 8445 or 8446 to a listener, or forward a port
  to Stalwart. `tailscale serve` passes 8445 to 8080 and 8446 to 8081, so an open 8446
  lets the LAN send a false PROXY header. The script reads ports, services, protocols,
  source ports and rich rules.
- A firewalld zone that the pod network shares with an uplink, or an uplink zone with
  target `ACCEPT`. Both can forward LAN traffic directly to the pods. An interface that no
  zone names counts as in the default zone, in the runtime and in the permanent settings.
  Bridges for local containers and VMs (Docker, Podman, libvirt, LXC, Incus) are not
  uplinks. An interface or source that the script does not know is one.
- Tailscale Funnel.

```bash
# on bihar
sudo scripts/stalwart-exposure-audit.sh --only host
# on a machine with the cluster's kubeconfig (bihar is only an agent)
scripts/stalwart-exposure-audit.sh --only cluster --context karnataka-k3s
```

**A listener on a tailnet address is not safe from the LAN.** Linux accepts a packet for
any of its addresses on any interface. A LAN machine with a static route to
`100.103.44.48` through bihar can reach port 8446 there if the LAN's zone allows it, and
the tailnet policy does not see that traffic. The script reports this as an exposure.

Then probe from a Linux machine on bihar's LAN, **with Tailscale off**. The routes also
test the tailnet address and the Service address:

```bash
lan=<bihar LAN IP>; svc=<stalwart ClusterIP>; ts=100.103.44.48
sudo ip route add $ts/32 via $lan; sudo ip route add $svc/32 via $lan
nc -zvw3 $lan 22; nc -zvw3 $ts 22        # control: SSH must connect
for a in $lan $ts $svc; do
  for p in 8080 8081 8445 8446; do nc -zvw3 $a $p; done   # each must fail
done
sudo ip route del $ts/32; sudo ip route del $svc/32
```

If SSH does not connect to an address, the other results for it prove nothing: use another
port that the LAN's zone allows as the control. The Service address has no control. If it
answers, the [NetworkPolicy](#who-can-connect) must close it: probe again after step 3
of the [rollout](#rollout).

Exit status 0 is a pass, 1 is an exposure, and 3 means that it could not check. Read
each `NOTE` line also: it shows an open port with no listener that the LAN can reach,
a forward to another host, or a zone or rule for local containers or VMs. Do not change
a zone that Docker or libvirt manages because of a `NOTE`. The script does not check
which pods can connect; the [pod check](stalwart-dcr.md#close-the-loopback-gap) does.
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

2. In the Caddyfile, accept the header from loopback only, turn off HTTP/3 and the admin
   API, and send the address to Stalwart:

   ```
   {
     admin off
     servers :443 {
       protocols h1 h2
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

   Merge this with the global options that are there now. Keep the `servers` block without
   an address: the `:8448` server for `mcp.reilly.asia` still uses its `trusted_proxies`.

   **Userspace mode also hands the other tailnet traffic to loopback**, and `TCPForward`
   covers only TCP port 443:

   - `protocols h1 h2`: Caddy serves HTTP/3 (UDP 443) by default and advertises it with
     `Alt-Svc`. Those requests get no PROXY header, so Stalwart would see `127.0.0.1`: never
     banned, and refused on `/admin` and `/jmap` by the hardening's 403 rule.
   - `admin off`: Caddy's admin API listens on loopback, port 2019. By how userspace mode
     works, a tailnet device that may reach that port can change the whole proxy, and that is
     probably so today. This was not tried. Without the API, `caddy reload` does not work:
     restart the Deployment to load a new Caddyfile.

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
  change. Restrict [who can connect](#who-can-connect) instead.
- If Stalwart moves to another node, change the entry to that node's `cni0` address.

### Who can connect

A client can write its own PROXY header on two ways to 8081, and each needs its own rule.

**1. Directly, from a pod: a NetworkPolicy.** This is the only policy for Stalwart. Pods
get 8081 from `home-proxy` and nothing else, so no pod reaches 8080:

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: stalwart-from-home-proxy-only
  namespace: identity
spec:
  podSelector:
    matchLabels:
      app: stalwart
  policyTypes: [Ingress]
  ingress:
    - from:
        - namespaceSelector:
            matchLabels:
              kubernetes.io/metadata.name: home-proxy
          podSelector:
            matchLabels:
              app: home-proxy
      ports:
        - port: 8081
```

- **It replaces `stalwart-no-pods-on-proxy-port`**, which an earlier version of
  [Stalwart: open client registration](stalwart-dcr.md#close-the-loopback-gap) gave. If
  that one is applied, remove it in the same change. It blocks `home-proxy` on 8081. And
  policies add up, so while it stays, 8080 is open to every pod.
- Apply it **together with** the move of `home-proxy` to 8081 (step 3 of the rollout).
  Earlier, it cuts off `home-proxy`, which still uses 8080. Later, a policy that is
  already there can block 8081.
- The kubelet probe and `tailscale serve` (8445 and 8446) come from the node itself. k3s
  always lets a node reach its own pods, so they should keep working. Test them.

**2. Through bihar's port 8446: the tailnet policy.** Only spindle may reach
`100.103.44.48:8446`. The NetworkPolicy does not help here, because Stalwart sees its own
node. Follow [the tailnet access rule](stalwart-dcr.md#close-the-loopback-gap), and note:

- Tailscale rules only allow. A rule for spindle does nothing while a wider rule still
  covers the port, so narrow the wider rule.
- Leave out **karnataka and bihar** also, not only personal devices. Pods on karnataka,
  which runs the pull-request builds, reach the tailnet through their node.
- Pods on bihar never enter the tailnet when they connect to bihar's own address (8445 and
  8446). Only bihar's firewall stops them there.

**Two more ways write the header themselves**, so a client cannot send a false one. They are
`tailscale serve` on 8445 and the `home-proxy` pod, which serves `https://id.home.reilly.asia`
and also answers other pods on its pod address:

- A pod that connects straight to the `home-proxy` pod reaches Stalwart with its own pod
  address. It can be banned, and after step 6 of the rollout both
  [administrator locks](stalwart-admin-hardening.md) refuse it.
- A connection to `https://id.home.reilly.asia` from a pod on either node, or to 8445 from a pod on karnataka,
  goes through the tailnet connection of that pod's node. `home-proxy` is a tailnet node of its own, so this includes
  bihar pods on that URL. Stalwart sees the node's tailnet address (karnataka's, or bihar's `100.103.44.48`),
  and both locks allow it. Leave karnataka out of 8445 in the tailnet's access rules, unless you sign in from
  it. That does not close `id.home.reilly.asia`, which is **left open for both**: a rule on `home-proxy:443`
  would also cut the two nodes off from the other `*.home.reilly.asia` services.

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

### Apply it

[`home-k3s/bihar/stalwart-ban-alert/apply.py`](https://github.com/hanthor/dotfiles/blob/master/home-k3s/bihar/stalwart-ban-alert/apply.py)
creates the webhook below, or changes the fields that differ, and reads it back. It reloads
settings only after a change, and does not touch other webhooks. The object also sets the
defaults that delivery depends on: an existing webhook with `level` `error`, for example,
gets no ban event. Use a tailnet machine with
`stalwart-cli` 2.0.2 or later.

```bash
cd home-k3s/bihar/stalwart-ban-alert
./apply.py --dry-run                 # the object, without the topic
read -rsp 'ntfy topic: ' NTFY_TOPIC; echo; export NTFY_TOPIC   # Bitwarden item ntfy-topic
export STALWART_URL=https://bihar.manatee-basking.ts.net:8445
export STALWART_USER=admin@reilly.asia   # asks for the password at each command
./apply.py && ./apply.py --test
unset NTFY_TOPIC
```

- `NTFY_TOPIC` is the topic name, not a URL. The script never prints it, and gives the object
  to `stalwart-cli` in a temporary file (mode 0600), not as an argument.
- `--test` posts to ntfy from your machine. It tests the headers, not Stalwart's delivery.
- If a run fails after it starts to write, run it again on the same machine. It reloads until
  a reload succeeds (marker: `~/.local/state/stalwart-ban-alert.reload-pending`). From another
  machine, run `stalwart-cli create Action/ReloadSettings --json '{}'`.
- A new topic makes a second webhook. Delete the old one (`stalwart-cli query WebHook --fields id,url`
  prints the topics).
- The field names and the CLI syntax were checked against the source of Stalwart v1.3.1 and
  `stalwart-cli` 2.0.2. Neither was run against a server.
- The script does not check `EventTracingLevel` objects. One that sets a ban event below
  `info`, or disables it, stops that alert.

The webhook object, with the topic filled in out of band and **never in git**. ntfy
[templates](https://docs.ntfy.sh/publish/#message-templating) make the message, so
no relay is necessary:

```json
{
  "url": "https://ntfy.sh/<topic>",
  "level": "info",
  "lossy": false,
  "throttle": 1000,
  "discardAfter": 300000,
  "timeout": 30000,
  "httpAuth": {
    "@type": "Unauthenticated"
  },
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

1. Run the audit and the LAN probe (decision 1). Close what they find first,
   except an answer from the Service address, which step 3 closes. Also run the
   [two false-header checks](stalwart-dcr.md#close-the-loopback-gap) once now, and keep
   the results: a port that answers now and gives `000` in step 5 proves that the rules
   work.
2. Create the webhook with [`apply.py`](#apply-it), then run `apply.py --test`. It posts a
   sample event for each address. `10.42.0.1` and `100.103.44.48` must give priority 5.
   `203.0.113.9` and `100.20.0.1` (public, although it starts with `100.`) must give 2.
3. First do [Before step 3](#before-step-3-keep-the-administrator-in), or this step can lock
   the administrator out. In **one change**, move `home-proxy` to 8081, apply the
   [NetworkPolicy](#who-can-connect), and remove `stalwart-no-pods-on-proxy-port` if it is
   there. `id.home.reilly.asia` can fail for a moment while this rolls out. Then save
   the output of `tailscale serve status --json` on bihar, and change the 8445 fallback there.
   Make sure that:
   - `kubectl -n identity get networkpolicy` lists only `stalwart-from-home-proxy-only`.
   - HTTP/3 is off. From a tailnet device, this prints a `200` line and no `alt-svc` line:

     ```bash
     curl -sS -D - -o /dev/null https://id.home.reilly.asia/.well-known/openid-configuration |
       grep -iE '^(HTTP|alt-svc)'
     ```

     A browser can remember the old `Alt-Svc` for 30 days. It should fall back to TCP, so also
     do the sign-ins below in a browser that used the site before, and check the logged address.
   - The admin API is off. From a tailnet device, this gives `000`:

     ```bash
     curl -s -m 10 -o /dev/null -w '%{http_code}\n' -H 'Host: localhost:2019' \
       http://<home-proxy tailnet IP>:2019/config/
     ```
   - The Stalwart pod stays `Ready`, and public sign-in works.
   - You can sign in at `https://id.home.reilly.asia/account` and at
     `https://bihar.manatee-basking.ts.net:8445/account`, and Stalwart logs the tailnet
     address of your device on listener `http-proxy` for both.
   - `admin@reilly.asia` can sign in at `https://bihar.manatee-basking.ts.net:8445/admin` in a
     private window and the pages load data, and `stalwart-cli query Account` works on that
     address. Do not start step 4 before this works: step 4 needs it.
4. Add the kubelet `/32` to `AllowedIp`. Then remove `10.42.0.0/16`, and run the
   `ReloadSettings` action.
5. Limit port 8446 to spindle in the tailnet policy. Make sure that the pod stays `Ready`
   and that public sign-in works. Then run the
   [false-header checks](stalwart-dcr.md#close-the-loopback-gap). A rule that has no effect
   shows no other sign. Each of these must fail to connect (`000`):
   - 8446, from a tailnet device that is not spindle.
   - 8446, from a pod on karnataka and from a pod on bihar.
   - 8081 and 8080, from a pod outside `home-proxy`, on both nodes.
6. If the administrator hardening is applied, remove `10.42.0.0/16` from the `allowedIps` of the
   administrator and of its API keys. Nothing uses it now. Keep the other four entries, and sign
   in on 8445 again.

### Before step 3: keep the administrator in

**First, web UI sign-in must work on every URL that the rollout uses.** Stalwart refuses it on a
hostname whose OAuth clients are not registered, and only
[step 0 of the administrator hardening](stalwart-admin-hardening.md#0-prepare-operator) registers them.
Do that step now, **also if you do not apply the rest of the hardening**. If you did it before
`id.home.reilly.asia` was in its list, create the two clients that are missing. Then sign in as
`admin@reilly.asia`, in a private window, on each of these. This is the baseline: a sign-in that fails
now says nothing about the rollout, so repair it before step 3. On the first two, open `/account` also.

- `https://bihar.manatee-basking.ts.net:8445/admin`
- `https://id.home.reilly.asia/admin`
- `http://localhost:18080/admin`, the [port-forward rescue](stalwart-admin-hardening.md#undo-and-rescue)

**Then check the two locks.** Step 3 moves port 8445 and `id.home.reilly.asia` from listener `http`
to `http-proxy`, and Stalwart then sees the device's tailnet address, not `10.42.0.0/16`. The
[administrator hardening](stalwart-admin-hardening.md) has two locks that look at exactly this.
Look at the live values, not at whether you think that it is applied:

```bash
stalwart-cli query Account --fields name,credentials --json | jq -c 'select(.name == "admin") | .credentials'
stalwart-cli query ApiKey --fields id,description,allowedIps --json   # the keys of the account that you use
stalwart-cli get Http --fields allowedEndpoints --json
```

| Lock | Safe for step 3 | If not |
|---|---|---|
| `allowedIps` of the administrator's password, and of each API key or app password | Empty, or it holds `100.64.0.0/10` **and** `fd7a:115c:a1e0::/48` | Do [step 3 of the hardening](stalwart-admin-hardening.md#3-refuse-the-administrator-from-public-addresses-operator) again. It sets both, and keeps `10.42.0.0/16` for the time until step 6 and for a rollback. |
| The 403 rule for `admin`, `jmap`, `scim` and `metrics` on `http-proxy` | Not there, or it has `is_ip_in_cidr` for the same two ranges | Do [step 4 of the hardening](stalwart-admin-hardening.md#4-close-the-admin-paths-on-the-public-listener-operator) again. It replaces the old rule. |

Either lock alone is sufficient to refuse the administrator. If neither is set, the locks need no change,
but the sign-ins above are still necessary. Apply the locks later only with the steps as they are now on
that page. Keep one signed-in admin session open during step 3.

### Rollback

Keep this order:

1. Add `AllowedIp 10.42.0.0/16` again and run `ReloadSettings`.
2. If you did step 6, put `10.42.0.0/16` back in the `allowedIps` of the administrator and of its
   API keys. Without it, the old path on 8080 refuses them.
3. Revert the change of step 3 as a whole: without its NetworkPolicy, the old Caddyfile works on
   8080 again, but keep `admin off`. Put the old 8445 fallback back too, with the target that you
   saved in step 3:

   ```bash
   sudo tailscale serve --tls-terminated-tcp=8445 off
   sudo tailscale serve --bg --https=8445 <saved target, on port 8080>
   ```

4. Sign in as the administrator on 8445.

Leave the tailnet ranges in `allowedIps` and in the 403 rule. They do no harm on the old path, and
the next attempt needs them.

If you are locked out, use `kubectl -n identity port-forward`: loopback is never banned, and both
locks allow it. Delete the `BlockedIp` entry there, then run `ReloadBlockedIps`.
