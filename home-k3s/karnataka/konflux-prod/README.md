# konflux-prod/ — Konflux production wiring on karnataka

Checked against the cluster on 2026-12-22:

| Part | State |
|---|---|
| T, tunnel | **Live**, but not from `cloudflared.yaml`: it is Deployment `cloudflared-konflux` in `pipelines-as-code`. `konflux.reilly.asia` answers |
| D, dex login | **Demo users removed.** One local account replaces them; its password is only on karnataka, in `~/.config/konflux/ui-login`. GitHub sign-in is prepared, waiting for the OAuth App (see below) |
| Q, quotas | **Not applied.** Kueue limits the builds instead (tuna-os/cluster `infrastructure/tekton-kueue`) |
| J, janitor | **Replaced** by `konflux-pod-reaper` and `tekton-pruner` (tuna-os/cluster `infrastructure/utah-packages-placement`) |

Merging this directory changes nothing on the cluster. Each piece is applied by hand, in the order below, during
the Phase 1 dual-run window (Konflux builds for real, GitHub CI stays the
authoritative publisher). Background: utah-packages#1481 and the
2026-12-18 prod-cutover plan.

| File | What | Apply |
|---|---|---|
| `cloudflared.yaml` | Cloudflare Tunnel `konflux.reilly.asia` → PaC controller | after T1–T2 |
| `dex-github-maintainers.patch.yaml` | dex GitHub connector, `projectbluefin/maintainers` only | D2, demo users still on |
| `rbac-maintainers.example.yaml` | per-maintainer RoleBindings (template) | D3, after first login |
| `dex-remove-demo.patch.yaml` | remove demo `staticPasswords` | D4, only after D3 verified |
| `quotas.yaml` | ResourceQuota + LimitRange for `default-tenant` | after live-usage check |
| `janitor.yaml` | hourly CronJob deleting Succeeded Tekton pods | dry-run first (J1) |

**No secrets in git.** Every credential below is created out of band as a
Kubernetes Secret from a file or a hidden prompt, and referenced by name.
Placeholders (`REPLACE_WITH_…`) fail closed: cloudflared will not start
with the placeholder tunnel UUID, and the RBAC example must not be applied
until real emails replace the placeholders.

## T. Cloudflare Tunnel → Pipelines-as-Code (replaces smee)

`konflux.reilly.asia` is the GitHub App webhook endpoint only. It routes
to `pipelines-as-code-controller.pipelines-as-code:8080` — **not**
`pipelines-as-code-webhook`, which is the Kubernetes admission webhook.

- **T1 (James, Cloudflare account).** With `reilly.asia` on Cloudflare:
  `cloudflared tunnel login`, then
  `cloudflared tunnel create konflux-karnataka`. This writes
  `~/.cloudflared/<TUNNEL_UUID>.json` (the credential — treat like a
  private key, never paste it anywhere) and prints the UUID. Then
  `cloudflared tunnel route dns konflux-karnataka konflux.reilly.asia`.
  Put the UUID (not a secret) into `cloudflared.yaml`, replacing
  `REPLACE_WITH_TUNNEL_UUID`, and commit that.
- **T2 (James, on karnataka).** Create the credentials Secret from the
  file, apply, and verify both replicas are Ready:
  `kubectl create namespace konflux-ingress` (or apply the manifest
  first), then
  `kubectl -n konflux-ingress create secret generic cloudflared-tunnel-credentials --from-file=credentials.json=$HOME/.cloudflared/<TUNNEL_UUID>.json`,
  then `kubectl apply -f cloudflared.yaml` and
  `kubectl -n konflux-ingress rollout status deploy/cloudflared`.
  Delete the local credentials file once the Secret exists, or keep it
  in Bitwarden — not in a home directory indefinitely.
- **T3 (James, GitHub App).** First confirm the tunnel answers:
  `curl -i https://konflux.reilly.asia/` should reach PaC (a 4xx from
  PaC is success; a Cloudflare 1033/502 is not). Then in the existing
  GitHub App's settings set the webhook URL to
  `https://konflux.reilly.asia/` and rotate the webhook secret at the
  same moment (new value into the PaC secret in-cluster, never chat/git).
  Confirm the App is installed on `projectbluefin/utah-packages` (and
  only the repos it should build), with permissions limited to checks,
  contents, issues and pull-requests write. Redeliver one recent webhook
  from the App's delivery log and watch a PipelineRun appear.
- **T4.** Keep the smee client running for one week and compare GitHub
  delivery logs; rollback at any point is pointing the App webhook URL
  back at smee. After a clean week, delete the smee deployment and
  revoke its channel.

## D. Dex: GitHub OIDC for maintainers, demo users removed

> **Done differently on 2026-12-22.** The UI address is
> `https://karnataka.manatee-basking.ts.net:9443` (tailnet only): `fqdn` in the Konflux
> CR, plus `tailscale serve --https=9443` to NodePort 30011. The demo users were
> replaced at once by one local account, so D4 is done and D1's lockout order no
> longer applies. The CR from before is in `~/.config/konflux/` on karnataka.
>
> To finish: create the OAuth App with callback
> `https://karnataka.manatee-basking.ts.net:9443/idp/callback`, then run
> `~/.local/bin/konflux-github-login` on karnataka. It stores the client secret and
> applies the connector.
>
> Anyone who can sign in has maintainer rights in `default-tenant` (RoleBinding
> `authenticated-konflux-maintainer`), so the team gate in dex decides who gets them.

Lockout-safe order: add GitHub login **alongside** the demo users, prove
it works, bind RBAC, and only then remove the demo users. Break-glass
throughout is the cluster-admin kubeconfig; dex being down must never
block builds (PipelineRuns are webhook-driven).

- **D1 (James).** Snapshot the current CR for rollback:
  `kubectl get konflux konflux -o yaml > konflux-cr-before-dex.yaml`
  (keep it out of git — it contains the demo password hashes). Note the
  current UI host: `kubectl get konflux konflux -o jsonpath='{.status.uiURL}'`.
  The OAuth callback is `https://<UI_HOST>/idp/callback`.
- **D2 (James, GitHub).** Create a GitHub **OAuth App** (separate from
  the PaC GitHub App) owned by the `projectbluefin` org so the
  maintainers team is visible to it; approve it under the org's
  third-party access settings if prompted. Homepage URL = the UI URL,
  Authorization callback URL = the D1 callback. Create the Secret
  without putting the client secret in shell history or chat, e.g. read
  it with a hidden prompt into
  `kubectl -n konflux-ui create secret generic github-client --from-literal=clientID=… --from-literal=clientSecret=…`.
  Then `kubectl patch konflux konflux --type=merge --patch-file dex-github-maintainers.patch.yaml`
  and wait for the operator to reconcile (`kubectl -n konflux-ui rollout status deploy/dex` if that is the deployment name on this install — check `kubectl -n konflux-ui get deploy`).
- **D3 (James + one other maintainer).** Log in to the UI via GitHub.
  Confirm `default-tenant` is visible; if it is not, the email dex
  issued needs bindings first — copy `rbac-maintainers.example.yaml`,
  fill in the exact email from the login, apply, and log in again. The
  proxy impersonates user email + `system:authenticated` only, so team
  membership alone grants login, not access. Repeat bindings per
  maintainer who should operate builds.
- **D4 (James).** Only with D3 verified:
  `kubectl patch konflux konflux --type=merge --patch-file dex-remove-demo.patch.yaml`.
  Verify: GitHub login still works, demo login
  (`user1@konflux.dev`) is gone, and audit bindings for the demo users:
  `kubectl get clusterrolebindings,rolebindings -A -o wide | grep konflux.dev`
  — remove anything that names them.
- **Rollback.** Re-apply the dex section from the D1 snapshot (emergency
  only; the demo password is public), fix the GitHub path, re-remove.

### UI hostname (open decision)

The tunnel hostname above fronts PaC only, so dex callbacks use whatever
UI host exists today (tailnet/port-forward). If maintainers should reach
the UI from the public internet, that needs a **second** hostname (e.g.
`konflux-ui.reilly.asia`) routed to the `proxy` Service in `konflux-ui`
(port 9443, TLS with the in-cluster `ui-ca`), plus
`spec.ui.spec.dex`'s sibling `ingress: {enabled: false, fqdn: …}` in the
Konflux CR so oauth2-proxy/dex issue URLs for that host, and the OAuth
callback updated to match. Not included here: publishing the UI is a
separate decision from publishing the webhook endpoint.

## Q. Quotas

Run the live-usage check at the top of `quotas.yaml` first, then
`kubectl apply -f quotas.yaml`. Sizing rationale (why requests are
16 CPU / 64Gi rather than the cutover plan's 8 / 32Gi at concurrency 8)
is in the file header. Rollback is deleting the two objects; nothing
already running is evicted either way.

## J. Janitor (succeeded pods)

- **J1.** `kubectl apply -f janitor.yaml` — it ships `DRY_RUN=true`.
  Trigger one run now
  (`kubectl -n default-tenant create job --from=cronjob/konflux-janitor janitor-check`)
  and read its logs: candidates should be exactly the succeeded Tekton
  pods older than 1h. After one cohort of sane dry-run output, flip
  `DRY_RUN` to `"false"` in git and re-apply.
- Failed pods are never deleted by this job (their logs are the triage
  evidence until utah-packages#1543 snapshots them). Acceptance: a full
  cohort with `/var` never crossing 88% from pod accumulation and zero
  manual pod deletions; only then re-test concurrency 12.

## What this does not do

Signing-key ceremony, GHCR publish authority, privileged-mock isolation
acceptance, ntfy alerting and the Phase 2 publisher switch are separate
decisions (utah-packages#1481); nothing here pre-empts them.
