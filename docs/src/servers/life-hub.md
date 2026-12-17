# Life hub and identity (bihar)

Personal finance, budgeting and life admin on Frappe, one sign-in through Stalwart, and
tailnet-only URLs under `home.reilly.asia`. Everything runs in bihar's k3s. Manifests and
build kits are in [`home-k3s/bihar/`](https://github.com/hanthor/dotfiles/tree/master/home-k3s/bihar).
Set up 2026-12-17. Roadmap and security work: [#515](https://github.com/hanthor/dotfiles/issues/515).

## URLs

| URL | What | Reachable from |
|---|---|---|
| `https://home.reilly.asia` | Redirects to the life hub | tailnet |
| `https://life.home.reilly.asia` | Frappe: ERPNext (accounts, budgets, bank reconciliation), Gameplan (`/g`), Drive (`/drive`), Insights (`/insights`), CRM (`/crm`), Wiki (`/wiki`). Lands on the **Life** workspace | tailnet |
| `https://chat.home.reilly.asia` | Fern, the Matrix client (password login to `matrix.reilly.asia`) | tailnet |
| `https://id.home.reilly.asia/admin` | Stalwart administration | tailnet |
| `https://vms.home.reilly.asia`, `https://books.home.reilly.asia` | Corral and RaveBSD books on karnataka | tailnet |
| `https://id.reilly.asia` | Stalwart: sign-in, account page, passkeys, OIDC issuer | **public** |
| `https://bihar.manatee-basking.ts.net:8444` (`/fern`), `:8445` | Fallback `tailscale serve` paths for Frappe/Fern and Stalwart | tailnet |

## How it fits together

```
tailnet client ──▶ *.home.reilly.asia (DNS-only A → 100.117.183.1, tailnet node `home-proxy`)
                    └▶ home-proxy pod: tailscale (userspace) + Caddy, wildcard cert via Cloudflare DNS-01
                        ├▶ life.life.svc:8080   Frappe (MariaDB, Redis, bench pod)
                        ├▶ fern.life.svc:80     Fern (built for /fern/)
                        ├▶ stalwart.identity.svc:8080
                        └▶ karnataka tailnet IP (vms, books)

internet ──▶ id.reilly.asia (DNS-only A → spindle 92.5.82.232)
              └▶ spindle Caddy ── PROXY v2 ──▶ bihar `tailscale serve --tcp=8446`
                                                └▶ Stalwart listener `http-proxy` (8081)
```

- **Namespaces:** `life` (Frappe, Fern), `identity` (Stalwart), `home-proxy`.
- **Images** are built on bihar and imported into k3s: `frappe-life-image/build.sh`
  (`localhost/frappe-life:v16-<hash>`), `fern-image/build.sh`, `home-proxy/build.sh`.
- **Stalwart's settings live in its registry**, not in the manifest: listeners `http` (8080)
  and `http-proxy` (8081, trusts PROXY headers from `10.42.0.0/16`), `AllowedIp 10.42.0.0/16`,
  domain `reilly.asia`, the OAuth client `frappe-life`, and the account `james@reilly.asia`.
  The mail listeners were removed until mail is set up.
- **Frappe's site configuration** (Social Login Key `stalwart`, the owner's user and roles,
  the Life workspace) is applied by `frappe-life-configure.py`, which is idempotent:

  ```bash
  kubectl --context bihar -n life exec -i deploy/frappe -c backend -- \
    sh -c 'cat > /tmp/c.py; cd /home/frappe/frappe-bench/sites; ../env/bin/python /tmp/c.py' \
    < home-k3s/bihar/frappe-life-configure.py
  ```

## Secrets

Kubernetes Secrets, created out of band (never in git). Bitwarden holds the people-facing ones.

| Secret | Holds | Bitwarden |
|---|---|---|
| `identity/stalwart-admin` | Stalwart administrator | `id.reilly.asia (Stalwart admin)` |
| `identity/stalwart-james` | Owner's SSO password | `id.reilly.asia (Stalwart SSO)` |
| `identity/oidc-frappe-life`, `life/oidc-stalwart` | Frappe's OAuth client secret | — |
| `life/life-secrets` | MariaDB root, Frappe `Administrator` (break-glass) | — |
| `home-proxy/ts-authkey`, `home-proxy/cloudflare` | Tailscale key (`tag:k8s`), Cloudflare DNS token | `cloudflare-api-token` |

## Gotchas

- **Spindle's Caddy container reads a stale Caddyfile** (single-file bind mount pinned to an old
  inode). Edit `/srv/spindle/Caddyfile` in place, then `docker cp` it to `/tmp/Caddyfile` and
  `caddy reload --config /tmp/Caddyfile`, as `hive-failover` does. See
  [#513](https://github.com/hanthor/dotfiles/issues/513) and `home-k3s/bihar/caddy-id.reilly.asia.snippet`.
- **Stalwart auto-ban:** every tailnet request reaches Stalwart from the k3s gateway `10.42.0.1`.
  A ban of that address once took sign-in down for everyone; `AllowedIp 10.42.0.0/16` prevents it.
  Lift a ban through a `kubectl port-forward` (loopback is never banned) and restart the pod.
- **Drive v0.4.5** cannot install on Frappe v16 as is (FULLTEXT index inside a transaction);
  the init container pre-creates the index and retries.
- **Frappe's Socket.IO** needs `webserver_host`/`webserver_port` in `common_site_config.json`
  (set by the init container).
- **Passkeys** are bound to the RP ID `id.reilly.asia`: renaming the issuer invalidates them.
