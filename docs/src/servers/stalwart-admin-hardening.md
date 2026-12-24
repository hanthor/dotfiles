# Stalwart administrator hardening

Runbook for [#508](https://github.com/hanthor/dotfiles/issues/508): make `admin@reilly.asia`
usable only over the tailnet, with a second factor, and separate from daily use.

**Status: not applied.** Every step below is **live operator work** on bihar's Stalwart and in
Bitwarden. Nothing in this repository applies it, because Stalwart keeps these settings in its
registry, not in the manifest. Tick the steps off in the issue.

| | |
|---|---|
| Server | Stalwart v1.3.1, namespace `identity`, pod on bihar |
| Public path | `https://id.reilly.asia` → spindle Caddy → PROXY v2 → listener `http-proxy` (8081). Stalwart sees the client's real IP. |
| Tailnet path | `https://bihar.manatee-basking.ts.net:8445` → listener `http` (8080). Stalwart sees an address in `10.42.0.0/16`. |
| Bitwarden | `id.reilly.asia (Stalwart admin)`, `id.reilly.asia (Stalwart SSO)` |

The commands and expected codes were tried on 2026-12-24 against a local Stalwart v1.3.1 with the
same two listeners, not against bihar. The browser steps and the Kubernetes steps were not tried.

## Read this first

- **Two locks, on purpose.** `allowedIps` on the administrator's password refuses the *account* from
  a public address. `allowedEndpoints` refuses the *admin paths* on the public listener. The first
  is the important one. The second still holds if spindle stops sending the client's IP.
- **The passkey does not work on the tailnet URL.** Stalwart accepts passkey sign-in only from the
  origin `https://id.reilly.asia`. After step 3 that origin is refused for the administrator, so the
  passkey is dormant and **password + TOTP over the tailnet is the working sign-in**. A passkey
  sign-in also skips the TOTP code. To use the passkey, `id.reilly.asia` would need a tailnet route.
- **Step 4 stops the public account page** (`https://id.reilly.asia/account`), which loads its data
  from `/jmap`. Use `/account` on the tailnet URL. Sign-in to other services is not affected.
  Registering a passkey, for any account, needs the public page: see
  [Undo](#undo-and-rescue) to lift the rule for a moment.
- Keep one signed-in admin session open until the last check passes.

## 0. Prepare (operator)

Use a tailnet computer that has a browser, [`stalwart-cli`](https://stalw.art/docs/management/cli/)
and `jq`. The CLI signs in through the browser; do not put the password on the command line.

```bash
export STALWART_URL=https://bihar.manatee-basking.ts.net:8445
stalwart-cli query Account --fields id,name,roles
kubectl --context karnataka-k3s -n identity get pods -o wide
```

Note the id of `admin`. The steps below call it `<admin-id>`.

**Check:** the recovery administrator must be off, because it skips both TOTP and `allowedIps`.
This prints `0`:

```bash
kubectl --context karnataka-k3s -n identity get deploy stalwart -o yaml | grep -c STALWART_RECOVERY
```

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

Do this before steps 3 and 4, which close the public path it needs.

1. Open `https://id.reilly.asia/account` as `admin@reilly.asia`, then
   **Account › Credentials › Passkeys**, and add one. It asks for the password and a TOTP code.
2. Save the passkey in the Bitwarden item, or on a hardware key.

**Check:** the command from step 1 also prints a line with `"type":"Passkey"`.

## 3. Refuse the administrator from public addresses (operator)

The loopback entries keep the `kubectl port-forward` rescue path open.

```bash
stalwart-cli update Account <admin-id> --json \
  '{"credentials/0/allowedIps": {"10.42.0.0/16": true, "127.0.0.1": true, "::1": true}}'
```

`credentials/0` must be the entry with `"type":"Password"` in the step 1 output. The restriction
covers password, passkey and OAuth sessions, and applies at once. App passwords and API keys have
their own `allowedIps`: delete any that the administrator does not need, and set the same value on
the others.

**Check:**

1. Sign in again on the tailnet URL. It works.
2. Sign in as `admin@reilly.asia` at `https://id.reilly.asia/account`, with the correct password and
   code. It fails, and the log has the reason:

   ```bash
   kubectl --context karnataka-k3s -n identity logs deploy/stalwart --since=5m | grep ip-unauthorized
   ```

   Try only once or twice: refused sign-ins count toward the ban of your public address. If the log
   shows `remoteIp` in `10.42.0.0/16` for this attempt, the PROXY header is missing on the public
   path and this lock does nothing. Repair that first.

## 4. Close the admin paths on the public listener (operator)

First save the current value, then set the rule. If `allowedEndpoints` is not the default
(`{"match":{},"else":"200"}`), merge the rule into it.

```bash
stalwart-cli get Http --fields allowedEndpoints --json | tee ~/stalwart-allowed-endpoints.bak.json
cat > /tmp/allowed-endpoints.json <<'EOF'
{"allowedEndpoints": {
  "match": {"0": {
    "if": "listener == 'http-proxy' && contains(['admin', 'jmap', 'scim', 'metrics'], split(path, '/')[1])",
    "then": "403"
  }},
  "else": "200"
}}
EOF
stalwart-cli update Http --file /tmp/allowed-endpoints.json
stalwart-cli create Action/ReloadSettings --json '{}'
```

The rule has no effect until the reload. `/login`, `/auth`, `/api`, `/.well-known` and `/dav` stay
public, because single sign-on and calendar clients use them.

**Check:** `id.reilly.asia` always goes through spindle, so any computer can run this.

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

Then sign in to one service through Stalwart, and open `/admin` on the tailnet URL. Both work.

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

## Undo and rescue

- **Lift the endpoint rule** (also for registering a passkey), then apply step 4 again:

  ```bash
  stalwart-cli update Http --json '{"allowedEndpoints": {"match": {}, "else": "200"}}'
  stalwart-cli create Action/ReloadSettings --json '{}'
  ```

- **Lift the address restriction:**
  `stalwart-cli update Account <admin-id> --json '{"credentials/0/allowedIps": {}}'`
- **Locked out on the tailnet URL:** loopback is exempt from both locks. Run
  `kubectl --context karnataka-k3s -n identity port-forward svc/stalwart 18080:8080`, then open
  `http://localhost:18080/admin`, or set `STALWART_URL=http://localhost:18080` for the CLI.
- **Lost the TOTP secret and the passkey:** Stalwart's
  [recovery mode](https://stalw.art/docs/configuration/recovery-mode) with `STALWART_RECOVERY_ADMIN` is the last resort. Remove
  the variable afterwards: that account skips TOTP and `allowedIps`.

## References

- Stalwart: [HTTP access control](https://stalw.art/docs/http/access-control),
  [Account object](https://stalw.art/docs/ref/object/account),
  [updating objects with the CLI](https://stalw.art/docs/management/cli/update)
- [Bihar](bihar.md), [Home k3s cluster](home-k3s.md), [Secrets with Bitwarden](../bitwarden.md)
