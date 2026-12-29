# Identity break-glass

Stalwart (`https://id.reilly.asia`) is the identity provider for the owner's services. It
needs two hosts: [bihar](bihar.md) runs it (namespace `identity`), and
[spindle](spindle-vps/README.md) is its public entrance. If either is down, single sign-on
(SSO) fails. This page says how to sign in without it. Issue:
[#514](https://github.com/hanthor/dotfiles/issues/514).

```
browser ─▶ id.reilly.asia ─▶ spindle Caddy ─ PROXY v2 ─▶ bihar `tailscale serve --tcp=8446` ─▶ Stalwart
tailnet ─▶ bihar.manatee-basking.ts.net:8445 ─▶ Stalwart (admin)
```

> **Status (2026-12-24):** written from the manifests, not from a drill. Nobody has tested
> these logins with a host switched off.

## What still works

| Down | SSO | Frappe (on bihar) | Matrix (on spindle) | Stalwart admin (on bihar) |
|---|---|---|---|---|
| Stalwart only | no | `Administrator` | password login | no |
| spindle | no | `Administrator`, over the tailnet | **down** | tailnet path |
| bihar | no | **down** | password login | **down** |

A break-glass login replaces SSO, not the host. When bihar is down, no login brings Frappe
back: repair bihar, or restore Frappe from its backup.

## Logins

The passwords are in Bitwarden, never here.

| Service | Where | Account | Password |
|---|---|---|---|
| Frappe | `https://life.home.reilly.asia/login`, or `https://bihar.manatee-basking.ts.net:8444/login` if `home-proxy` is down (tailnet) | `Administrator` | Secret `life/life-secrets`, key `admin-password`. [Copy it to Bitwarden](#copy-the-frappe-password-to-bitwarden) |
| Matrix | Any Matrix client, homeserver `reilly.asia`. The Fern client runs on bihar, so use another one when bihar is down | The owner's Matrix account | Its Matrix password, not the SSO password |
| Stalwart | `https://bihar.manatee-basking.ts.net:8445/admin` (tailnet; spindle answers 404 for `/admin`) | Bitwarden item `id.reilly.asia (Stalwart admin)` | The same item, with a TOTP code after the [hardening](stalwart-admin-hardening.md) |

- **Keep Matrix password login on**, also after Matrix gets SSO
  ([#501](https://github.com/hanthor/dotfiles/issues/501)). It is the only way in when
  bihar is down.
- The item `id.reilly.asia (Stalwart SSO)` is the owner's normal SSO account. It does not
  help when SSO is down.
- If the tailnet admin path fails but Stalwart runs, forward the port and open
  `http://localhost:18080/admin`. Sign-in on this URL and on the tailnet URL needs
  [step 0 of the hardening runbook](stalwart-admin-hardening.md#0-prepare-operator), so do that step
  before an outage:

  ```bash
  kubectl --context karnataka-k3s -n identity port-forward svc/stalwart 18080:8080
  ```

### Copy the Frappe password to Bitwarden

Do this **before** an outage. `kubectl` needs karnataka's API server, so the Secret is not
a sure source during one. This does not print the password:

```bash
export BW_SESSION=$(bw unlock --raw)
kubectl --context karnataka-k3s -n life get secret life-secrets -o json |
  jq '{type: 1, name: "life.home.reilly.asia (Frappe Administrator)", notes: null,
       login: {username: "Administrator", password: (.data["admin-password"] | @base64d)}}' |
  bw encode | bw create item >/dev/null
```

Then sign in to Frappe once with the new item. Frappe reads the Secret only when it creates
the site, so the two can differ. If the sign-in fails, set a new password at the prompt and
put it in both places:

```bash
kubectl --context karnataka-k3s -n life exec -it deploy/frappe -c backend -- \
  bench --site life set-admin-password
```

## DNS is manual

`id.reilly.asia` is a DNS-only A record in Cloudflare that points to spindle
(`92.5.82.232`). Like [spindle's other records](spindle-vps/README.md#3-dns-cutover), a
person changes it by hand. Nothing checks health or fails over.

- **bihar down:** do not change DNS. The record points to spindle, not bihar.
- **spindle down:** there is no second public entrance to point to. Use the logins above.
  If spindle is rebuilt with a new address, change the record by hand.

Keep the name `id.reilly.asia`. [Passkeys](stalwart-passkeys.md) and the OIDC issuer are bound to it.

## Decision: no cold standby on karnataka

**Recommended 2026-12-24: do not prepare a standby. Keep an off-host backup, and restore it
on karnataka by hand only if bihar is gone for days.** Nothing is deployed for this, so the
decision is easy to reverse.

| | Cold standby (backup restore, not replication) | No standby |
|---|---|---|
| bihar down | SSO returns after a manual restore, but Frappe, its only user today, is down too | Matrix password login works |
| spindle down | No help: the public entrance is gone | The same |
| Data | Changes since the last backup are lost, including new passkeys and revoked access | No change |
| Risk | Two live copies with different accounts if bihar returns | None |
| Work | Volumes, manifests, regular drills, a switch in spindle's Caddy | None |

Both hosts are in one k3s cluster, but that does not give failover: Stalwart's data is on
bihar's disk, so the pod cannot start on karnataka without a restore.

Look at this again when a service that does **not** run on bihar accepts only SSO, or when
Frappe can run on karnataka.

### If bihar is gone for days

This depends on the backups in [#505](https://github.com/hanthor/dotfiles/issues/505).
**Until an off-host backup exists and a restore has been tested, losing bihar's disk loses
every account, passkey and OAuth client.** In outline (not tested):

1. Make sure that bihar's copy cannot start again: keep bihar off, or its
   `deployment/stalwart` at 0 replicas.
2. Through the cluster's git repository, not `kubectl apply`, give Stalwart new, empty
   volumes on karnataka. Restore the newest backup into them, with the Stalwart version
   that made it.
3. On karnataka, forward tailnet TCP port 8446 to Stalwart's `http-proxy` port (8081).
4. In spindle's Caddyfile, change the upstream of `id.reilly.asia` from bihar
   (`100.103.44.48:8446`) to karnataka (`100.66.158.127:8446`). Keep `proxy_protocol v2`.
   Reload Caddy. DNS does not change.
5. Sign in at `https://id.reilly.asia/account`. Check for access that was revoked after the
   backup, and revoke it again. If step 4 of the [hardening](stalwart-admin-hardening.md) was in the
   backup, that page does not work, and bihar's tailnet URL is gone. Forward the port as in
   [Logins](#logins) and use `http://localhost:18080/account`, which step 0 of the hardening registers.
