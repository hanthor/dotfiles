# Stalwart administrator hardening

Runbook for [#508](https://github.com/hanthor/dotfiles/issues/508): make `admin@reilly.asia`
unusable from the public internet, with a second factor, and separate from daily use. Pods in the
cluster can still try to sign in: see [what the locks leave open](#what-the-locks-leave-open).

**Status: not applied.** Every step below is **live operator work** on bihar's Stalwart and in
Bitwarden. Nothing in this repository applies it, because Stalwart keeps these settings in its
registry, not in the manifest. Tick the steps off in the issue.

| | |
|---|---|
| Server | Stalwart v1.3.1, namespace `identity`, pod on bihar |
| Public path | `https://id.reilly.asia` → spindle Caddy → PROXY v2 → listener `http-proxy` (8081). Stalwart sees the client's real IP. |
| Tailnet path | `https://bihar.manatee-basking.ts.net:8445` → listener `http` (8080). Stalwart sees an address in `10.42.0.0/16`. After the [client-IP rollout](stalwart-client-ip.md#rollout): listener `http-proxy` (8081), and the device's own tailnet address. |
| Bitwarden | `id.reilly.asia (Stalwart admin)`, `id.reilly.asia (Stalwart SSO)` |

The commands and expected codes were tried on 2026-12-24 against a local Stalwart v1.3.1 with the
same two listeners, not against bihar. Web UI sign-in was tried by sending the same requests as the
page, not in a browser. Passkeys and the Kubernetes steps were not tried.

Upstream has withdrawn v1.3.1 and asks users to move to
[v1.3.2](https://github.com/stalwartlabs/stalwart/releases/tag/v1.3.2). Upgrade before you apply this.
The sign-in, API key, lock and undo checks gave the same results on v1.3.2. The commands that add and
remove the step 4 rule were tried on v1.3.2 only. So were the tailnet ranges in steps 3 and 4, with false
PROXY headers in place of the rollout.

## Read this first

- **Two locks, on purpose.** `allowedIps` on the administrator's password refuses the *account* from
  a public address. `allowedEndpoints` refuses the *admin paths* on the public listener. The first
  is the important one. The second still holds if spindle stops sending the client's IP.
- **The locks do not separate the tailnet from the cluster.** Until the
  [client-IP rollout](stalwart-client-ip.md#rollout), Stalwart sees both as `10.42.0.0/16`, so any pod,
  including a pull-request build, can still try the administrator's sign-in. Only the password and TOTP
  stop it. The rollout closes most of this: see [what the locks leave open](#what-the-locks-leave-open).
- **Both locks must allow the tailnet device addresses**, `100.64.0.0/10` and `fd7a:115c:a1e0::/48`. After the
  client-IP rollout, the tailnet path arrives on `http-proxy` with those addresses. A lock without them then
  refuses the administrator and the API keys on the tailnet, and only the `port-forward` rescue is left.
  Steps 3 and 4 below have them, so this runbook works before and after the rollout. An earlier version did
  not: if you applied that one, do both steps again **before** the rollout.
- **Order with the other Stalwart pages.** Do these in this order:
  1. [Token policy](stalwart-token-policy.md), with check 14. That check needs a CLI browser sign-in,
     which both the registration block and step 3 stop.
  2. [Registration block](stalwart-dcr.md). Its commands use the password, which the CLI cannot use
     once TOTP is on.
  3. This runbook.

  The [client-IP rollout](stalwart-client-ip.md#rollout) can come before or after this runbook, but only with
  steps 3 and 4 as they are now. It always needs step 0 first, because its checks sign in to the web UI.

  Another order also works, but use the [temporary API key](#temporary-api-key) for the CLI commands on
  those pages after step 1 here. Check 14 then has no replacement.
- **The passkey does not work on the tailnet URL.** Stalwart accepts passkey sign-in only from the
  origin `https://id.reilly.asia`. After step 3 that origin is refused for the administrator, so the
  passkey is dormant and **password + TOTP over the tailnet is the working sign-in**. A passkey
  sign-in also skips the TOTP code. To use the passkey, `id.reilly.asia` would need a tailnet route.
- **Step 4 stops the public account page** (`https://id.reilly.asia/account`), which loads its data
  from `/jmap`. Use `/account` on the tailnet URL. Sign-in to other services is not affected.
  Registering a passkey, for any account, needs the public page: see
  [Undo](#undo-and-rescue) to lift the rule for a moment.
- **After step 3 the CLI cannot sign in through the browser.** Whatever `STALWART_URL` says, it opens the
  sign-in page at the public `https://id.reilly.asia`, which then refuses the administrator. `--user`
  with a password fails too, because it cannot send a TOTP code. The CLI needs a
  [temporary API key](#temporary-api-key) from the web UI.
- **The web UI signs in only on hostnames that Stalwart knows.** Step 0 registers the two tailnet
  URLs and the rescue URL. Do not start step 3 before sign-in on the tailnet URL works.
- Keep one signed-in admin session open until the last check passes.

## 0. Prepare (operator)

Use a tailnet computer that has a browser, [`stalwart-cli`](https://stalw.art/docs/management/cli/)
and `jq`. For this step only, the CLI signs in with the password, which it asks for. This works with or
without the [registration block](stalwart-dcr.md), but not after TOTP is on: if you repeat this step
later, use the [temporary API key](#temporary-api-key). Do not put the password on the command line.

```bash
export STALWART_URL=https://bihar.manatee-basking.ts.net:8445
export STALWART_USER=admin@reilly.asia
unset STALWART_TOKEN STALWART_PASSWORD
stalwart-cli query Account --fields id,name,roles
kubectl --context karnataka-k3s -n identity get pods -o wide
```

Note the id of `admin`. The steps below call it `<admin-id>`.

**Check:** the recovery administrator must be off, because it skips both TOTP and `allowedIps`.
This prints `0`:

```bash
kubectl --context karnataka-k3s -n identity get deploy stalwart -o yaml | grep -c STALWART_RECOVERY
```

### Let the web UI sign in on the tailnet and rescue URLs

Stalwart trusts its web UI only on the public hostname. On another one, sign-in stops with
`Unknown client id` or `Client metadata documents are disabled`, unless that URL is registered as an
OAuth client. List the clients, then create the ones that are missing:

```bash
stalwart-cli query OAuthClient --fields id,clientId,scopes
for base in https://bihar.manatee-basking.ts.net:8445 https://id.home.reilly.asia \
    http://localhost:18080; do
  for app in admin account; do
    stalwart-cli create OAuthClient --json "{
      \"clientId\": \"$base/$app/oauth-client.json\",
      \"description\": \"Stalwart web UI ($base/$app)\",
      \"redirectUris\": {\"$base/$app/oauth/callback\": true},
      \"grantTypes\": {\"authorizationCode\": true, \"refreshToken\": true},
      \"scopes\": {\"full\": true}}"
  done
done
```

The web UI must also ask for full access, or it signs in but can load nothing. Take the id of
`Stalwart Web Interface` from the first command. If the application already lists other scopes, keep
them in the value. The restart loads the change and stops sign-in for a short time:

```bash
stalwart-cli query Application --fields id,description,oauthScopes
stalwart-cli update Application <application-id> --json '{"oauthScopes": {"urn:stalwart:oauth:scope:full": true}}'
kubectl --context karnataka-k3s -n identity rollout restart deploy/stalwart
kubectl --context karnataka-k3s -n identity rollout status deploy/stalwart
```

**Check:** in a private window, sign in as `admin@reilly.asia` at
`https://bihar.manatee-basking.ts.net:8445/admin`. A page asks you to allow access, then the admin pages
load. Do the same at `https://id.home.reilly.asia/admin`, which was not part of the local trial, and on
the rescue URL, `http://localhost:18080/admin`, while this runs:

```bash
kubectl --context karnataka-k3s -n identity port-forward svc/stalwart 18080:8080
```

### Temporary API key

The CLI commands in steps 1 to 5 and in [Undo](#undo-and-rescue) use this key. It works before and after
the locks. It has all the administrator's permissions and **skips TOTP**, so keep it short-lived and do
not store it, not even in Bitwarden. Make a new one each time.

1. Open `https://bihar.manatee-basking.ts.net:8445/account` as `admin@reilly.asia`, then
   **Account › Credentials › API Keys**, and add a key:
   - expiry: tomorrow
   - allowed IPs: `10.42.0.0/16`, `127.0.0.1`, `::1`, `100.64.0.0/10` and `fd7a:115c:a1e0::/48`
   - permissions: inherit
2. Give the key to the CLI. `read` keeps it out of the shell history:

   ```bash
   export STALWART_URL=https://bihar.manatee-basking.ts.net:8445
   unset STALWART_USER   # the CLI does not accept a user and a key together
   read -rs STALWART_TOKEN && export STALWART_TOKEN
   ```

3. When you finish, delete the key on the same page and run `unset STALWART_TOKEN`.

**Check:** `stalwart-cli query ApiKey` lists the key, with its expiry date.

## 1. Rotate the password and add TOTP (operator)

1. Generate a new password in the Bitwarden item `id.reilly.asia (Stalwart admin)` and save it.
2. Open `https://bihar.manatee-basking.ts.net:8445/account` as `admin@reilly.asia`, then
   **Account › Credentials › Password**. Set the new password.
3. On the same page, turn on the authenticator code. Store the TOTP secret in the same Bitwarden item.
4. The Secret `identity/stalwart-admin` holds a copy of the password. Bitwarden must be the only
   place, so confirm that nothing uses the Secret (also search `hanthor/home-cluster`), then delete it:

   ```bash
   kubectl --context karnataka-k3s -n identity get deploy,sts,cronjob -o yaml | grep -c stalwart-admin   # 0
   kubectl --context karnataka-k3s -n identity delete secret stalwart-admin
   ```

**Check:** sign out and in again on the tailnet URL. The old password fails, and the new one asks for
a code. The account shows `"totp":true`:

```bash
stalwart-cli query Account --fields name,credentials --json | jq -c 'select(.name == "admin")
  | .credentials[] | {type: .["@type"], totp: (.otpUrl != null), allowedIps}'
```

## 2. Register the passkey (operator)

Do this before steps 3 and 4, which close the public path it needs. Register the
[passkeys of the owner's normal account](stalwart-passkeys.md) before step 4 too.

1. Open `https://id.reilly.asia/account` as `admin@reilly.asia`, then
   **Account › Credentials › Passkeys**, and add one. It asks for the password and a TOTP code.
2. Save the passkey in the Bitwarden item, or on a hardware key.

**Check:** the command from step 1 also prints a line with `"type":"Passkey"`.

## 3. Refuse the administrator from public addresses (operator)

If you still want check 14 of the [token policy](stalwart-token-policy.md#revocation-of-a-live-token),
do it first.

`10.42.0.0/16` is the whole pod network, not only the tailnet path: see
[what the locks leave open](#what-the-locks-leave-open). **Do not leave out the last two entries.** They are
the tailnet's device addresses, which Stalwart sees after the
[client-IP rollout](stalwart-client-ip.md#rollout); without them that rollout locks the administrator out.
They do not open the account to the internet, where these addresses are not routed.
The loopback entries keep the `kubectl port-forward` rescue path open.

```bash
stalwart-cli update Account <admin-id> --json \
  '{"credentials/0/allowedIps": {"10.42.0.0/16": true, "127.0.0.1": true, "::1": true,
    "100.64.0.0/10": true, "fd7a:115c:a1e0::/48": true}}'
```

`credentials/0` must be the entry with `"type":"Password"` in the step 1 output. The restriction
covers password, passkey and OAuth sessions, and applies at once. App passwords and API keys have
their own `allowedIps`. The step 1 check lists them: keep the temporary API key, which already has the
same value, and delete the others. If one must stay, set the same value on it. For a key of the administrator,
take its id from `stalwart-cli query ApiKey`:

```bash
stalwart-cli update ApiKey <key-id> --json \
  '{"allowedIps": {"10.42.0.0/16": true, "127.0.0.1": true, "::1": true,
    "100.64.0.0/10": true, "fd7a:115c:a1e0::/48": true}}'
```

**Check:**

1. Sign in again on the tailnet URL. It works. `stalwart-cli query Account` works too, with the
   temporary API key.
2. Sign in as `admin@reilly.asia` at `https://id.reilly.asia/account`, with the correct password and
   code. It fails, and the log has the reason:

   ```bash
   kubectl --context karnataka-k3s -n identity logs deploy/stalwart --since=5m | grep ip-unauthorized
   ```

   If it prints nothing, run `stalwart-cli query Tracer`. The pod log has these lines only when a
   `Stdout` tracer is enabled; with a `Log` tracer they are in that tracer's directory in the pod.

   Try only once or twice: refused sign-ins count toward the ban of your public address. If the log
   shows `remoteIp` in `10.42.0.0/16` for this attempt, the PROXY header is missing on the public
   path and this lock does nothing. Repair that first.

## 4. Close the admin paths on the public listener (operator)

An update replaces the whole `allowedEndpoints` value, which also holds the
[registration block](stalwart-dcr.md) when that is applied. So first save the current value and add the
rule to it. You can run this more than once: it does not add the rule twice, and each run saves to a new
file. It also replaces the rule of an earlier version of this page.

**Do not leave out `TAILNET`.** After the [client-IP rollout](stalwart-client-ip.md#rollout) the tailnet path
uses `http-proxy` too, and a rule without it refuses `/admin` and the CLI there.

```bash
TAILNET="is_ip_in_cidr(remote_ip, '100.64.0.0/10') || is_ip_in_cidr(remote_ip, 'fd7a:115c:a1e0::/48')"
PATHS="contains(['admin', 'jmap', 'scim', 'metrics'], split(path, '/')[1])"
RULE="listener == 'http-proxy' && !($TAILNET) && $PATHS"
stalwart-cli get Http --fields allowedEndpoints --json |
  tee ~/stalwart-allowed-endpoints.$(date +%Y%m%dT%H%M%S).json |
  jq --arg rule "$RULE" --arg paths "$PATHS" '.allowedEndpoints
    | .match |= with_entries(select(.value.if | endswith($paths) | not))
    | .match += {(([.match | keys[] | tonumber] | max // -1) + 1 | tostring): {if: $rule, then: "403"}}
    | {allowedEndpoints: .}' | tee /tmp/allowed-endpoints.json
```

Look at the printed value. With the registration block applied, it must hold both rules:

```json
{"allowedEndpoints": {
  "match": {
    "0": {"if": "starts_with(path, '/auth/register')", "then": "403"},
    "1": {"if": "listener == 'http-proxy' && !(is_ip_in_cidr(remote_ip, '100.64.0.0/10') || is_ip_in_cidr(remote_ip, 'fd7a:115c:a1e0::/48')) && contains(['admin', 'jmap', 'scim', 'metrics'], split(path, '/')[1])", "then": "403"}
  },
  "else": "200"
}}
```

Without the block, only the second rule is there, with the number `0`. The first rule that matches wins,
so no rule before it may allow the same paths. Then apply it:

```bash
stalwart-cli update Http --file /tmp/allowed-endpoints.json
stalwart-cli create Action/ReloadSettings --json '{}'
```

The rule has no effect until the reload. `/login`, `/auth`, `/api`, `/.well-known` and `/dav` stay
public, because single sign-on and calendar clients use them.

**Check:** `id.reilly.asia` always goes through spindle, which sends the computer's public address, so any
computer except spindle can run this.

```bash
for p in jmap jmap/session scim/v2/Users metrics/prometheus admin login .well-known/openid-configuration auth/jwks.json; do
  printf '%s %s\n' "$(curl -s -o /dev/null -w '%{http_code}' "https://id.reilly.asia/$p")" "/$p"
done
```

| Path | Before | After |
|---|---|---|
| `/jmap` | 404 | **403** |
| `/jmap/session` | 200 | **403** |
| `/scim/v2/Users`, `/metrics/prometheus` | 403, 404 | 403 |
| `/admin` | 404 (spindle) | 404 (spindle) |
| `/login`, `/.well-known/openid-configuration`, `/auth/jwks.json` | 200 | 200 |

Then sign in to one service through Stalwart, and open `/admin` on the tailnet URL. Both work. If the
registration block is applied, run [its check](stalwart-dcr.md#check) again too.

Last, change the "Single sign-on" link in `home-k3s/bihar/home-proxy/agent-docs/llms.txt` to the
tailnet `/account` URL, because the public page no longer works.

## 5. Confirm that `james@reilly.asia` is not an administrator (operator)

```bash
stalwart-cli query Account --fields name,roles,permissions --json |
  jq -e 'select(.name == "james") | .roles["@type"] == "User" and .permissions["@type"] == "Inherit"'
stalwart-cli get Authentication --fields defaultUserRoleIds
stalwart-cli query Role --fields id,description
```

**Check:** the first command prints `true`, and the default user roles hold only the role `User`.
No output from the first command means that it found no such account, which is not a pass.
If it prints `false`, look at the account before you change it. This returns it to a plain user:

```bash
stalwart-cli update Account <james-id> --json '{"roles": {"@type": "User"}, "permissions": {"@type": "Inherit"}}'
```

## 6. Remove the logs that hold the bootstrap password (operator)

The password is no longer valid, but its log line can remain. Search bihar, and karnataka if the pod
ever ran there. The commands print file names only, never the password:

```bash
sudo find /var/log/pods /var/backups/bihar-pre-join -type f -path '*identity_stalwart*' \
  -exec zgrep -l 'temporary administrator account' {} +
```

Kubernetes removes a pod's logs with the pod. This stops sign-in for a short time:

```bash
kubectl --context karnataka-k3s -n identity delete pod -l app=stalwart
kubectl --context karnataka-k3s -n identity rollout status deploy/stalwart
```

Run the search again. Delete each file that is still listed with `sudo rm`, after you look at its
path. If `/var/backups/bihar-pre-join` holds archives, list their contents too: the search does not
open them.

**Check:** the search prints nothing on each host, and this prints `0`:

```bash
kubectl --context karnataka-k3s -n identity logs deploy/stalwart | grep -c 'temporary administrator account'
```

## 7. Finish (operator)

Delete the temporary API key in the web UI on the tailnet URL, then run `unset STALWART_TOKEN`.

**Check:** **Account › Credentials › API Keys** no longer lists it.

## What the locks leave open

The locks stop the public internet. They do not limit the administrator to tailnet devices, so do not
tick "restrict to the tailnet path" in the issue as fully done while these are open:

- **Port 8080, from any pod.** Before the [client-IP rollout](stalwart-client-ip.md#rollout), the tailnet
  path and every pod reach Stalwart from `10.42.0.0/16`, so neither lock refuses a pod, and pull-request
  builds run in pods. The rollout closes this: its
  [NetworkPolicy](stalwart-client-ip.md#who-can-connect) lets no pod reach 8080, and its last step removes
  `10.42.0.0/16` from the administrator's `allowedIps`.
- **`https://id.home.reilly.asia` from a pod on either node, and port 8445 from a pod on karnataka.** Such a
  pod reaches the tailnet through its node. This is true on bihar too for `id.home.reilly.asia`, because
  `home-proxy` is a tailnet node of its own. After the rollout, Stalwart sees the node's tailnet address
  (karnataka's, or bihar's `100.103.44.48`), which both locks allow. Failed sign-ins can then ban that
  address, which they cannot do before. For 8445, leave karnataka out of that port in the tailnet's access
  rules. `id.home.reilly.asia` is **left open for both**: a rule on `home-proxy:443` would also cut the two
  nodes off from the other `*.home.reilly.asia` services. A pod on bihar connects to 8445 on its own node,
  without the tailnet, so only bihar's firewall is in the way there.
- **A false PROXY header.** The `http-proxy` listener believes the address in the PROXY header. A pod on
  port 8081, or a tailnet device or pod on bihar's port 8446, can claim to be `127.0.0.1`, which is exempt
  from both locks. The NetworkPolicy and the tailnet access rule in
  [Close the loopback gap](stalwart-dcr.md#close-the-loopback-gap) close this together. Neither is tested.

In each case an attacker still needs the password and a TOTP code, or a valid API key.

## Undo and rescue

The commands need a new [temporary API key](#temporary-api-key), because the CLI cannot sign in by
itself after step 3. Delete the key afterwards.

- **Lift the endpoint rule** (also for registering a passkey). This removes only the rule from step 4.
  Do not reset the whole value: that also removes the [registration block](stalwart-dcr.md), without a
  warning.

  ```bash
  PATHS="contains(['admin', 'jmap', 'scim', 'metrics'], split(path, '/')[1])"
  stalwart-cli get Http --fields allowedEndpoints --json |
    jq --arg paths "$PATHS" '{allowedEndpoints: (.allowedEndpoints
      | .match |= with_entries(select(.value.if | endswith($paths) | not)))}' | tee /tmp/allowed-endpoints.json
  stalwart-cli update Http --file /tmp/allowed-endpoints.json
  stalwart-cli create Action/ReloadSettings --json '{}'
  ```

  **Check:** the printed value no longer has the rule but still has every other one, and
  `https://id.reilly.asia/jmap/session` gives 200. After you register the passkey, do step 4 again.

- **Lift the address restriction:**
  `stalwart-cli update Account <admin-id> --json '{"credentials/0/allowedIps": {}}'`.
  A new passkey for the administrator needs both locks lifted. Apply step 3 again afterwards.
- **Locked out on the tailnet URL:** loopback is exempt from both locks. Run
  `kubectl --context karnataka-k3s -n identity port-forward svc/stalwart 18080:8080`, then sign in at
  `http://localhost:18080/admin` with the password and TOTP code. Use port 18080: it is part of the
  URL that step 0 registers. For the CLI, make the temporary API key at `http://localhost:18080/account`
  and set `STALWART_URL=http://localhost:18080`. Without a key, the CLI goes to the public sign-in page
  here too.
- **Lost the TOTP secret, or no web UI sign-in works:** Stalwart's
  [recovery mode](https://stalw.art/docs/configuration/recovery-mode) with `STALWART_RECOVERY_ADMIN` is the last resort. Remove
  the variable afterwards: that account skips TOTP and `allowedIps`.

## References

- Stalwart: [HTTP access control](https://stalw.art/docs/http/access-control),
  [Account object](https://stalw.art/docs/ref/object/account),
  [web UI hostnames](https://stalw.art/docs/management/webui/),
  [API keys](https://stalw.art/docs/auth/authentication/api-key/),
  [updating objects with the CLI](https://stalw.art/docs/management/cli/update)
- [Bihar](bihar.md), [Home k3s cluster](home-k3s.md), [Secrets with Bitwarden](../bitwarden.md)
