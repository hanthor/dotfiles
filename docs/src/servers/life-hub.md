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
| `identity/oidc-spindle` | Spindle's OAuth client secret (#501) | — |
| `life/backup-oci` | Write-only Oracle upload URL (PAR) | `life-backups (bihar Frappe → Oracle)` (with the age identity) |
| `life/life-secrets` | MariaDB root, Frappe `Administrator` (break-glass) | — |
| `home-proxy/ts-authkey`, `home-proxy/cloudflare` | Tailscale key (`tag:k8s`), Cloudflare DNS token | `cloudflare-api-token` |

## Backups (#505)

`home-k3s/bihar/life-backup.yaml`: CronJob `life/life-backup`, nightly at 03:30 UTC.
`bench backup --with-files` (database, public and private files, site config) is tarred and encrypted with
`age` to a public key, then:

- the last 7 copies are kept on PVC `life/life-backups` on bihar;
- one copy per night is PUT to Oracle Object Storage, bucket `life-backups` (namespace in the Bitwarden item,
  eu-frankfurt-1, tenancy `jreilly1821`, versioning on), through a **write-only** pre-authenticated request
  (secret `life/backup-oci`). Bihar can add objects but cannot list, read or delete them.
  **The PAR expires 2028-12-31**; mint a new one before then (`oci os preauth-request create
  --access-type AnyObjectWrite`) and replace the secret.

The age identity and the PAR are only in Bitwarden: `life-backups (bihar Frappe → Oracle)`.

Run one now: `kubectl -n life create job backup-$(date +%s) --from=cronjob/life-backup`.

**Restore** (verified 2026-12-17 from the Oracle copy):

```sh
oci os object get --bucket-name life-backups --name life-<stamp>.tar.age --file b.tar.age
bw get item 'life-backups (bihar Frappe → Oracle)' | jq -r .notes | grep '^AGE-SECRET-KEY-' > id.txt
age -d -i id.txt b.tar.age | tar x          # *-database.sql.gz, *-files.tar, *-private-files.tar, *-site_config_backup.json
# copy them into the frappe pod, then:
bench --site life restore <db.sql.gz> --with-public-files <files.tar> --with-private-files <private-files.tar>
```

A failed run is visible only as a failed Job (`kubectl -n life get jobs`); alerting is #506.

## Matrix sign-in through Stalwart (#501, staged)

Stalwart already has the OAuth client `spindle` (redirect `https://auth.reilly.asia/upstream/callback/stalwart`;
secret in `identity/oidc-spindle`). What is left waits for a Spindle release that carries
[tuna-os/spindle#1177](https://github.com/tuna-os/spindle/issues/1177): admin `external_ids`, which ties the
existing `@james:reilly.asia` to the Stalwart identity. Without it the first Stalwart sign-in is refused,
because Stalwart's `preferred_username` is an email address and never a localpart.

1. Upgrade spindle's `image:` to that release (see `spindle-vps/upgrade-to-main.md`).
2. Copy the secret to `/srv/spindle/stalwart-client.secret`, mount it read-only at
   `/etc/spindle/stalwart-client.secret`, and append to `/srv/spindle/spindle.toml`:

   ```toml
   [[auth.upstream_oidc]]
   id = "stalwart"            # part of every link and of the callback URL: never rename
   name = "reilly.asia SSO"
   issuer = "https://id.reilly.asia"   # no trailing slash: Stalwart's issuer, compared literally
   client_id = "spindle"
   client_secret_file = "/etc/spindle/stalwart-client.secret"
   token_endpoint_auth_method = "client_secret_post"
   ```

3. Link the account. Stalwart's `sub` is its numeric account id, not the email:

   ```sh
   curl -X PUT -H "Authorization: Bearer $ADMIN_TOKEN" \
     https://matrix.reilly.asia/_synapse/admin/v2/users/@james:reilly.asia \
     -d '{"external_ids":[{"auth_provider":"stalwart","external_id":"<sub>"}]}'
   ```

   `<sub>` is `2` for `james`: the registry id `c` is Stalwart's base-32 text for account 2 (`a` = 0).
   Spindle does not log the subject of a refused sign-in, so do not look for it there. Leave
   `link_existing_by_email` off: the admin link is exact, and email matching is not needed.
4. Password login stays available as the break-glass path.

## Gotchas

- **Spindle's Caddy** mounts `/srv/spindle/caddy-etc` at `/etc/caddy` (since 2026-12-17; before that
  a single-file mount served a stale copy, [#513](https://github.com/hanthor/dotfiles/issues/513)).
  Edit, then `docker exec spindle-caddy-1 caddy reload --adapter caddyfile --config /etc/caddy/Caddyfile`.
- **Stalwart auto-ban:** every tailnet request reaches Stalwart from the k3s gateway `10.42.0.1`.
  A ban of that address once took sign-in down for everyone; `AllowedIp 10.42.0.0/16` prevents it.
  Lift a ban through a `kubectl port-forward` (loopback is never banned) and restart the pod.
- **Drive v0.4.5** cannot install on Frappe v16 as is (FULLTEXT index inside a transaction);
  the init container pre-creates the index and retries.
- **Frappe's Socket.IO** needs `webserver_host`/`webserver_port` in `common_site_config.json`
  (set by the init container).
- **Passkeys** are bound to the RP ID `id.reilly.asia`: renaming the issuer invalidates them.
