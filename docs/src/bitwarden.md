# Secrets with Bitwarden

All secrets live in [Bitwarden](https://bitwarden.com/) and are resolved at runtime.

## How It Works

1. `just apply` uses `scripts/bw-resolve.sh local` to resolve a session from the environment, `/tmp/bw_session`, or an interactive unlock.
2. The recipe validates the session and runs `bw sync` with a 15-second timeout before invoking `scripts/run-units.sh`. If resolution or sync fails it continues with `--no-secrets`.
3. Unit helpers validate `BW_SESSION` or `/tmp/bw_session` noninteractively, and honor `UNITS_NO_SECRETS=1`. Units handle unavailable sessions and items independently; inspect their `SKIPPED` and `PARTIAL` output.

For `just apply-tags` with a secret-bearing tag such as `kube`, `ai`, `omp`, `shell` or `dotfiles`, the recipe resolves and syncs a session before running. If this fails it runs the selected units with secrets disabled and returns nonzero. Unrelated tags do not prompt.

## Remote Apply

`just apply-remote <host>` resolves a session on the target. `just apply-remote-tags <host> <tags>` does so only for explicitly secret-bearing tags:

1. When resolution is needed, it runs `scripts/bw-resolve.sh remote <host>`, which unlocks Bitwarden **on the
   remote** and prints that host's session token. If the remote CLI is logged
   out it tries `bw login --apikey` with the `bw-api-key` item from your local
   vault; to unlock it pipes the master password (item `James Bitwarden`) over
   stdin, falling back to an interactive `bw unlock` over `ssh -t`.
2. Sends a resolved remote session through SSH `SendEnv=BW_SESSION`, not in the command line. The target SSH daemon must accept `BW_SESSION`; if it rejects a resolved session, the apply aborts. `apply-remote` also atomically replaces the remote's `/tmp/bw_session` with a mode-0600 file; it never writes through an existing symlink and aborts if caching fails. Bootstrap uses the same private replacement when caching a validated session.
3. The remote full apply, or a targeted apply with a secret-bearing tag, resolves and syncs a session before invoking native units. Other targeted applies do not prompt for one.

**Caveat:** sessions are host-specific. If remote resolution fails, the target apply still attempts its own local session resolution and sync; if that fails, it runs units with secrets disabled, and targeted secret applies return nonzero. Each unit determines how to preserve or report existing data; consult its reference.

## Vault Items

Common items consumed by units and scripts (the unit sources and their configuration are authoritative):

| Bitwarden Item | Type | Used By |
|---------------|------|---------|
| `<login>@<machine>` | SSH Key | `ssh-keys` unit — per-machine ed25519 keys |
| `tailscale-apikey` | Login (password) | `tailscale` unit — join and stale-device API cleanup |
| `kubeconfig-karnataka-k3s` | Secure note (`notes` field) | `kube` unit — active Karnataka K3s credentials, context `karnataka-k3s`, merged as the fleet default |
| `kubeconfig`, `talosconfig` | Secure notes | `kube` unit — retained home Talos recovery credentials; never repurpose for K3s |
| `kubeconfig-aws-migration`, `talosconfig-aws-migration` | Secure notes | `kube` unit — retained credentials for the terminated AWS cluster |
| `accounts.firefox.com` | Login + TOTP | `browser-fxa` unit — Firefox Account credentials |
| `beeper` | Login + custom fields `imap_host`, `recovery_key`, optional `imap_user` | `beeper-login` unit — username is the Beeper email, password its IMAP app password; `recovery_key` is the Beeper Recovery Code |
| `github-token` | Login (password) | `github` unit — PAT for `gh` |
| `atuin.sh` | Login + custom field `key` | `atuin` unit — history sync |
| `deepseek-api-key`, `tavily-api-key` | Login (password) | `shell-ai` unit — shell environment |
| `forgejo`, `meta-api-key`, `kiro-api-key` | Secure notes | `shell-ai` unit — shell environment (`forgejo` has an `API Token:` line) |
| `omp-auth-broker-token` | Login (password) | `omp` unit — broker client token (item configurable) |
| `forgejo.manatee-basking.ts.net` | Login | `forgejo-registry` unit — Podman registry login |
| `ntfy-topic` | Login (password) | `notify-failure` — ntfy topic for failure alerts, written to `~/.config/notify-failure.env` on a secret-enabled apply |
| `stalwart-backup` (**to create**) | Login + custom fields `STALWART_BACKUP_AGE_RECIPIENT` (age **public** key), `STALWART_BACKUP_UPLOAD_URL`, `DISCORD_WEBHOOK_URL` | `system-services` unit — written to `~/.config/stalwart-backup.env` on karnataka by a secret-enabled apply; see [Stalwart backup](servers/stalwart-backup.md#remaining-steps) |
| `spindle-stalwart-oidc` | Login (password) | `docs/src/servers/spindle-vps/deploy.sh --render-only <dir> --stalwart` — secret of the Stalwart OAuth client `spindle` |
| `bw-api-key` | Login | `scripts/bw-resolve.sh` — `bw login --apikey` on a remote |
| `James Bitwarden` | Login | `scripts/bw-resolve.sh` — non-interactive unlock on a remote |

### Recovery items (not read by any unit)

These items are kept so that you can rebuild a lost host by hand. No unit reads them.

| Bitwarden Item | Type | Holds |
|---------------|------|-------|
| `stalwart-backup age identity` (**to create**) | Secure Note | The age private key that decrypts the [Stalwart backups](servers/stalwart-backup.md). Never written to a backup host |
| `hive-github-app-hanthor-hive-agent` | Secure Note | School's GitHub App: App ID, installation ID, PEM private key (the hub mounts the same key). See [Hive](cluster/hive.md#github-apps) |
| `hive-github-app-tuna-reef-hive` | Secure Note | Reef's GitHub App: App ID, installation ID, PEM private key |
| `hive-spindle-env` | Secure Note | The hives' `.env` (hub secret, dashboard token, omp broker token, provider keys). It was `/srv/hives/.env` on spindle and is now `/var/srv/hives/.env` on bihar and karnataka. The item name has not changed |

### Kubernetes Secrets: identity, Life Hub and home-proxy

Bitwarden is the source of truth for these Secrets. They are created by hand on the home
cluster and are never in git. The value is in the item's password field unless the row says
otherwise.

| Secret | Keys | Bitwarden item |
|--------|------|----------------|
| `identity/stalwart-admin` | see the live Secret | `id.reilly.asia (Stalwart admin)` |
| `identity/stalwart-james` | see the live Secret | `id.reilly.asia (Stalwart SSO)`. Temporary: see below |
| `life/oidc-stalwart` | `client-secret` | `life/oidc-stalwart` (**to create**) |
| `identity/oidc-frappe-life` | see the live Secret | `life/oidc-stalwart`: the same OAuth client secret |
| `identity/oidc-spindle` | see the live Secret | `identity/oidc-spindle` (**to create**): Spindle's OAuth client secret |
| `life/life-secrets` | `db-root-password` | `life/life-secrets db-root-password` (**to create**) |
| | `admin-password` | `life.home.reilly.asia (Frappe Administrator)`. If it is missing, [create it from the break-glass page](servers/identity-break-glass.md#copy-the-frappe-password-to-bitwarden) |
| `life/backup-oci` | `par_url` | `life-backups (bihar Frappe → Oracle)`: the write-only Oracle upload URL. Open the item to find it: it also holds the `age` identity that decrypts the backups. The URL expires 2028-12-31 |
| `home-proxy/cloudflare` | `CF_API_TOKEN` | `cloudflare-api-token`: the Cloudflare DNS token. Open the item to see which field holds it |
| `home-proxy/ts-authkey` | `TS_AUTHKEY` | None. It is a single-use Tailscale key: make a new one with `tag:k8s` when you recreate the Secret |

List the keys of a Secret without its values:

```bash
kubectl --context karnataka-k3s -n identity get secret stalwart-admin -o json | jq '.data | keys'
```

**Fill the vault first.** For each item marked "to create", make a Login item with the value
that is in the cluster now. For the Frappe password, use the break-glass page: it also checks
that the value works. Do this before you delete or rebuild anything: there is no other copy.

**Recreate a Secret** (bash, unlocked vault). Values do not appear in the process list, and
an empty or missing item stops the command:

```bash
(
  set -euo pipefail
  db=$(bw get password 'life/life-secrets db-root-password'); [ -n "$db" ]
  admin=$(bw get password 'life.home.reilly.asia (Frappe Administrator)'); [ -n "$admin" ]
  kubectl --context karnataka-k3s -n life create secret generic life-secrets --dry-run=client -o yaml \
    --from-file=db-root-password=<(printf %s "$db") \
    --from-file=admin-password=<(printf %s "$admin") |
    kubectl --context karnataka-k3s apply --server-side --force-conflicts -f -
)
```

The other Secrets use the same form with their own namespace, name, keys and items. Then
restart the workloads that read the Secret.

A Secret is only a copy of the credential. To **change** a password, change it in the
application (MariaDB, Frappe, Stalwart) and in Bitwarden, then recreate the Secret. The OAuth
client secret must be the same in Stalwart's `frappe-life` client and in both Secrets.
Spindle's must be the same in Stalwart's `spindle` client.

**Remove `identity/stalwart-james`** when the owner has changed that password and enrolled
passkeys. First make sure that nothing reads it:

```bash
kubectl --context karnataka-k3s -n identity get deploy,sts,cronjob -o yaml | grep stalwart-james   # no output
kubectl --context karnataka-k3s -n identity delete secret stalwart-james
```

## Running Without Secrets

For fast iteration that doesn't need the vault — packages, dotfiles, desktop config — use the explicit no-secrets path:

```bash
just apply-nosecrets   # git pull + native units with --no-secrets
dots                   # alias: cd to the repo + just apply-nosecrets
```

The systemd update service calls `apply-nosecrets`, so units receive `--no-secrets` even if a cached session exists.

## No Session?

If Bitwarden can't unlock (first run, no BW CLI installed, vault genuinely locked on this host), `just apply` skips secret work and continues with non-secret configuration. A targeted secret apply (`just apply-tags`) also continues non-secret work but exits non-zero, so the requested secret update is not mistaken for success.

## Seeding New Secrets

```bash
# Push retained home-only configs to their historical Bitwarden notes:
just seed-kube
```

`seed-kube` reads `~/.kube/config-home-talos` and `~/.talos/config`, not the
merged K3s default `~/.kube/config`. It only handles the two retained home
Talos notes. The `*-aws-migration` notes remain recovery material maintained
by hand; the separate `kubeconfig-karnataka-k3s` note is provisioned privately
from the current K3s server. See the [kube unit](roles/kube.md#bitwarden-contract)
for its exact format. Do not upload active K3s credentials into historical notes.
