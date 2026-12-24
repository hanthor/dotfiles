# Stalwart: open client registration

Decision record for [#509](https://github.com/hanthor/dotfiles/issues/509), 2026-12-24.
Status: **recommended, not applied**. Applying it is an operator step on the live server.

**Decision:** refuse `/auth/register` on every Stalwart listener, keep client-ID metadata documents
disabled, and pre-register the few clients we need. One setting does it, and one undoes it.

The public listener alone is not enough. The tailnet and every pod in the cluster, including
pull-request builds, reach the other listener, and a client ID issued there also works on the public issuer.

## What is really exposed

Read from the Stalwart v1.3.1 source and tested on a throwaway instance of the `v1.3.1` image's
binary. The live server was not probed, apart from reading its public discovery document.

| Concern in the issue | Stalwart v1.3.1 |
|---|---|
| Arbitrary redirect URI | No. An anonymous client may use only `http://127.0.0.1/…`, `http://[::1]/…` or a private scheme with a dot in it. An `https` redirect gets 400. |
| Registry growth | No. The client ID (`swc1.…`) is the encrypted metadata itself. Nothing is stored. |
| Metadata documents | `clientMetadataDocuments` is `Disabled` by default. Discovery always says they are supported, whatever the setting. Confirm the live value [below](#apply). |
| Arbitrary client name | **Yes.** The consent page marks the client "Unverified application", but shows the name it chose. |
| Phishing | **Yes, through the device grant**, which needs no redirect. |

The attack: register "TunaOS sign-in" with the scope `urn:stalwart:oauth:scope:full`, start a device
sign-in, and send the owner the `https://id.reilly.asia/device/?code=…` link. The link is genuine. If the
owner approves, the attacker holds a token and a refresh token with the owner's full access. In the test,
that token could use the admin API. The device page has no redirect host to show.

## Which clients need registration

| Client | Needs it? | Instead |
|---|---|---|
| Frappe (`frappe-life`), Spindle (`spindle`) | No | Already registered, with a secret |
| Agents using the life hub's MCP server | No | They register with Frappe, not with Stalwart |
| tuna-auth, one client per machine | No | Its broker reads a fixed `client_id` from its configuration. Its registration request is not wired in, and v1.3.1 refuses it anyway (no `redirect_uris`: 400). |
| GOA OAuth mail provider | By design, yes; [not built yet](https://github.com/tuna-os/tuna-desktop/blob/main/docs/design/accounts-sso.md) | One shared public client, `tuna-accounts`. The provider needs a way to be given a client ID. |
| `stalwart-cli` | Only for its default sign-in, with no user, token or client ID given. It registers a client named "Stalwart CLI". | `STALWART_USER` and the password, as [below](#apply), or an API key once the administrator has TOTP |

So no service in use today should break, but **`stalwart-cli` commands without a user stop working**: they
end with `client registration refused: HTTP 403`. The interactive console (`stalwart-cli` with no arguments,
or `stalwart-cli tui`) asks for a user name and password instead. A client ID it saved earlier works until the encryption key is
[replaced](#what-the-block-leaves-open). Do not pre-register a client for it (`--client-id`): it needs the
scope `full`, so anyone could use that known ID for the device attack, and it would show as verified.

The tailnet URL is no way around the block, for the CLI or any other client that uses discovery. Discovery
always gives the public address, `https://id.reilly.asia/auth/register`.

There is also a later cost: GOA cannot add an account on this server until it
accepts a client ID, and a shared client loses the per-machine name on the consent page. Other people's
Stalwart servers are not affected.

## Options

| Option | Verdict |
|---|---|
| **Refuse registration on every listener** | **Chosen.** Stops new anonymous clients, except for [one gap](#what-the-block-leaves-open). Needs no new software. |
| Refuse it on the public listener only | Leaves it open to the tailnet and to every pod, and nothing needs it there. |
| Initial access token | Not available for public clients in v1.3.1. Clients with a secret already need a signed-in account with permission to create clients. |
| Loopback and private-scheme redirects only | Already enforced, and does not stop the device grant. |
| Expire unused clients | Nothing is stored to expire. `expiresAt` exists only on pre-registered clients. |
| Full redirect host on the consent page | Already shown for the browser flow. The device flow has none. |
| Rate limit | Already there: 100 anonymous requests a minute per IP by default, shared by all endpoints. One registration is enough for the attack. |
| Alert on new clients | Useful as a second layer. Stalwart logs `auth.client-registration` with the client's IP, and a `WebHook` can send it. After the block, only a client that Stalwart sees as loopback can cause it, so each event needs a look. |
| Block it in spindle's Caddy | Works too, but only for the public path, and the rule would be on another host, away from Stalwart's settings. |

## Apply

Needs [`stalwart-cli`](https://github.com/stalwartlabs/cli) (tested with v2.0.2), a tailnet machine, and the
Bitwarden item `id.reilly.asia (Stalwart admin)`. The CLI asks for the password. It also needs `jq`.

**After step 1 of the [administrator hardening](stalwart-admin-hardening.md)** the password alone no longer
works in the CLI, because TOTP is on. For every command on this page, run `unset STALWART_USER` and use the
[temporary API key](stalwart-admin-hardening.md#temporary-api-key).

This block and the [token policy](stalwart-token-policy.md) can be applied in either order: the commands on
both pages use the user name and password. Only
[check 14](stalwart-token-policy.md#revocation-of-a-live-token) of the token policy must come before this
block, because it needs the CLI's browser sign-in, which the block stops.

```bash
export STALWART_URL=https://bihar.manatee-basking.ts.net:8445
export STALWART_USER=<admin user name>

# 1. Look first. "Client ID Metadata Documents" should be Disabled.
stalwart-cli get Http
stalwart-cli get OidcProvider

# 2. Refuse registration on every listener. This adds the rule to those already there.
RULE="starts_with(path, '/auth/register')"
stalwart-cli get Http --fields allowedEndpoints --json |
  jq --arg rule "$RULE" '.allowedEndpoints
    | .match |= with_entries(select(.value.if != $rule))
    | .match += {(([.match | keys[] | tonumber] | max // -1) + 1 | tostring): {if: $rule, then: "403"}}
    | {allowedEndpoints: .}' | tee /tmp/dcr-block.json
stalwart-cli update Http --file /tmp/dcr-block.json

# 3. Only if step 1 did not show Disabled.
stalwart-cli update OidcProvider --json '{"clientMetadataDocuments":"disabled"}'

# 4. Without this, the saved settings do not take effect.
stalwart-cli create Action --json '{"@type":"ReloadSettings"}'
```

- The update replaces the whole "Allowed endpoints" value, so look at what step 2 prints: it must still hold
  the rules that were there, such as the one from the
  [administrator hardening](stalwart-admin-hardening.md#4-close-the-admin-paths-on-the-public-listener-operator).
  The first rule that matches wins, so no rule before this one may allow `/auth/register`.
- Keep `starts_with`. `/auth/register/` and `/auth/register/x` also register a client, so an exact match
  can be bypassed.
- The rule does not apply to loopback clients (Stalwart's lockout protection), so do not test it through
  `kubectl port-forward`.

## Check

Run it from a tailnet machine. For each address, expect `403` three times, then `200`. Before the change,
the first three give `201`. The first address is the public path, on listener `http-proxy`. The second is the
tailnet path. It leads to listener `http`, which the pods can also reach, until the
[client-IP rollout](stalwart-client-ip.md#rollout). After that, it leads to `http-proxy` too, and no pod except
`home-proxy` may connect to Stalwart directly: the [pod check](#close-the-loopback-gap) tests that.

```bash
for u in https://id.reilly.asia https://bihar.manatee-basking.ts.net:8445; do
  for p in /auth/register /auth/register/ /auth/register/x; do
    curl -s -o /dev/null -w "%{http_code} $u$p\n" -H 'Content-Type: application/json' \
      -d '{"client_name":"dcr-check","redirect_uris":["http://127.0.0.1/cb"]}' "$u$p"
  done
  curl -s -o /dev/null -w "%{http_code} $u discovery\n" "$u/.well-known/openid-configuration"
done
```

Then sign in to Frappe once, and to Stalwart's `/admin` page on the tailnet URL. That page needs
[step 0 of the administrator hardening](stalwart-admin-hardening.md#0-prepare-operator).

## Undo

This removes only the registration rule. Do not reset the whole value: that also removes the
administrator hardening's rule.

```bash
RULE="starts_with(path, '/auth/register')"
stalwart-cli get Http --fields allowedEndpoints --json |
  jq --arg rule "$RULE" '{allowedEndpoints: (.allowedEndpoints
    | .match |= with_entries(select(.value.if != $rule)))}' | tee /tmp/dcr-block.json
stalwart-cli update Http --file /tmp/dcr-block.json
stalwart-cli create Action --json '{"@type":"ReloadSettings"}'
```

## What the block leaves open

- **Client IDs issued before the block keep working**, including for the device attack. They never expire.
  The only way to cancel them is to replace `OidcProvider.encryptionKey` and reload. That key also encrypts
  every OAuth token, so everyone must sign in again; pre-registered clients stay. It cannot be undone
  without the old key. **Do this last**, at a quiet moment, when the block, the NetworkPolicy and the tailnet
  access rule are in place and every check on this page passes. If any path is still open, someone can get a
  client ID under the new key, and only another replacement cancels it.
- **A client that claims to be loopback can still register.** Stalwart never applies the rule to loopback
  addresses, and the `http-proxy` listener (8081) believes the address in the PROXY header of any connection
  from the pod network. So a pod can send a false header with `127.0.0.1` and get `201`. In the test, this
  worked. Spindle's Caddy writes the real address, so the internet cannot do this.
  There are two ways to reach that listener, and each needs its own fix [below](#close-the-loopback-gap):
  - *Directly on port 8081*, from any pod. The NetworkPolicy stops this.
  - *Through bihar's tailnet port 8446.* `tailscale serve` passes the bytes on, with the false header, and
    Stalwart sees a connection from its own node, which the NetworkPolicy allows. Tailnet devices can probably
    do this. So can pods on karnataka, which runs the pull-request builds: they reach the tailnet through
    their node. The tailnet access rule stops both.
- **Until these are closed, and as a habit:** never approve a device code you did not start yourself.

### Close the loopback gap

**Pods need both steps.** The NetworkPolicy alone leaves port 8446 open to them. Neither step is tested.

**1. NetworkPolicy.** Use the one in
[Stalwart client IPs and auto-ban](stalwart-client-ip.md#who-can-connect). It lets only `home-proxy` reach
port 8081, and no pod reach 8080. **Follow steps 1 to 3 of [its rollout](stalwart-client-ip.md#rollout)**:
the policy and the move of `home-proxy` to 8081 must land together, or `id.home.reilly.asia` stops working.
An earlier version of this page gave a policy named `stalwart-no-pods-on-proxy-port`. If it is applied,
remove it in that same change. The two do not work together.

The public path should keep working, because k3s always lets a node reach its own pods and
`tailscale serve` runs on the same node.

**2. Tailnet access rule.** In the Tailscale admin console, change the access rules so that only spindle can
reach `100.103.44.48:8446`.

- Tailscale rules only allow; they cannot deny. A new rule for spindle has no effect while a wider rule, such as
  "everything to everything", still covers the port. Narrow the wider rule.
- The rule must also leave out karnataka and bihar, not only personal devices.
- Leave the other ports as they are. The cluster's own traffic uses the tailnet.

The rule does not cover pods on bihar itself: their traffic to bihar's own address never enters the tailnet.
There, bihar's firewall must refuse them. The [documented rules](home-k3s.md) open only the kubelet port to
pods, so it should; the pod check below tests it.

**3. Check.** Run the public [check](#check) again: it must still give the same results, which also shows that
spindle still gets through. Then run these two, which send a false header.

From the tailnet machine that just ran the public check (not spindle), with curl 8.2 or later. Expect `000`
with exit 7 or 28 (no connection):

```bash
curl -s -m 10 -o /dev/null -w '%{http_code} exit=%{exitcode}\n' --haproxy-clientip 127.0.0.1 \
  -H 'Content-Type: application/json' \
  -d '{"client_name":"dcr-check","redirect_uris":["http://127.0.0.1/cb"]}' \
  http://100.103.44.48:8446/auth/register
```

From a pod on each node:

```bash
cat > /tmp/dcr-pod-check.sh <<'SH'
curl -sk -m 10 -o /dev/null -w "%{http_code} control\n" https://kubernetes.default.svc/
try() {
  curl -s -m 10 -o /dev/null -w "%{http_code} exit=%{exitcode} $1\n" -H 'Content-Type: application/json' \
    -d '{"client_name":"dcr-check","redirect_uris":["http://127.0.0.1/cb"]}' "$@"
}
try http://stalwart.identity.svc:8080/auth/register
try http://stalwart.identity.svc:8081/auth/register --haproxy-clientip 127.0.0.1
try http://100.103.44.48:8446/auth/register --haproxy-clientip 127.0.0.1
true
SH
for node in karnataka bihar; do
  echo "== $node"
  kubectl --context karnataka-k3s -n default run "dcr-check-$node" --rm -i --restart=Never \
    --pod-running-timeout=5m --image=docker.io/curlimages/curl:8.18.0 \
    --overrides="{\"apiVersion\":\"v1\",\"spec\":{\"nodeName\":\"$node\"}}" \
    --command -- sh -c "$(cat /tmp/dcr-pod-check.sh)"
done
```

Expect, on both nodes:

| Line | Expect | Otherwise |
|---|---|---|
| control | `401` or `403` | `000`: the pod has no working network or DNS, so the other results prove nothing |
| 8080 | `000` | Any other code: the NetworkPolicy does not work, or the old one is still there |
| 8081 | `000` | Any other code: the NetworkPolicy does not work |
| 8446 | `000` | Any other code on karnataka: the access rule is still too wide. On bihar: its firewall lets pods in |

With `000`, `exit` must be 7 (refused) or 28 (timeout). Any other value is not a pass: 6 means that the name
was not found, and 52 or 56 that something accepted the connection. Stalwart itself must be up, which the
public check shows.

Any HTTP code from these three ports means that a path is open; `201` means that it also registers clients.
Do not replace the encryption key until every result is as expected.

To undo these steps, follow the [rollback](stalwart-client-ip.md#rollback) of that page for the policy, and
restore the old access rule.

## Pre-registered clients, when they are needed

Create these when tuna-auth or the GOA provider is ready to use them, not before. Neither can ask for `full`.

```bash
# tuna-auth: device sign-in, identity only.
stalwart-cli create OAuthClient --json '{"clientId":"tuna-login","description":"Tuna login",
  "redirectUris":{},"grantTypes":{"deviceCode":true,"refreshToken":true},"scopes":{}}'

# GOA: browser sign-in. Any port on loopback matches; the path must match exactly.
stalwart-cli create OAuthClient --json '{"clientId":"tuna-accounts","description":"Tuna Accounts",
  "redirectUris":{"http://127.0.0.1/callback":true,"http://[::1]/callback":true},
  "grantTypes":{"authorizationCode":true,"refreshToken":true},
  "scopes":{"mail":true,"calendars":true,"contacts":true}}'
```

These are public clients: anyone can use the name `tuna-login` to start a device sign-in, and it shows as
verified. The most they can get is the owner's identity, not mail or admin access.

## Review this when

- Stalwart is upgraded: run every check on this page again.
- Stalwart [moves to karnataka](identity-break-glass.md#if-bihar-is-gone-for-days): port 8446 moves with it, so
  the access rule and the checks need the new address.
- Stalwart gains an initial access token for public clients, or a switch for anonymous registration.
- The GOA mail provider is ready.
