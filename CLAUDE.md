# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

Native Bash-unit dotfiles + infra for a personal fleet (desktops, servers, VPS). Machines manage themselves locally via `just`, `scripts/run-units.sh`, mise and chezmoi. Secrets come from Bitwarden at runtime — the repo is public, no secrets in git.

Three distinct concerns live here:
1. **Workstation config** (`units/`, `home/`, `host_vars/`, `group_vars/`) — shells, packages, browser, SSH, Tailscale, kubeconfig, etc.
2. **Home servers** (`home-k3s/`, `hives/`) — bihar and karnataka run Bluefin and form one k3s cluster: karnataka is the server, bihar an agent. The hives are off; hive-lite replaced them for `tuna-os/*`. `talos-k8s/` is the **archived** Talos-era IaC (kept for tests/history; do not apply). Current state of every host: [`docs/src/fleet.md`](docs/src/fleet.md).
3. **TunaOS AWS account** — in use again since 2026-12-22 for RunsOn CI runners and Kiro, managed from [tuna-os/ci](https://github.com/tuna-os/ci/blob/main/docs/runs-on-aws.md), not from here. The old fleet deployment (`aws/`) stays retired: its OpenTofu module was removed after the final deletion on 2026-10-29, and `aws/` is an archive pointer, not a deployment path. Handbook: [`docs/src/servers/aws/README.md`](docs/src/servers/aws/README.md).

### Where things run (see [`docs/src/fleet.md`](docs/src/fleet.md))

- **bihar** — Bluefin (`utah:testing`), WiFi, `100.103.44.48`, `ssh james@bihar`. k3s **agent** of karnataka since 2026-12-19, tainted `tuna-os/slow-link=true:NoSchedule`. Runs the Life Hub, identity and home-proxy, the image and build caches, and most Konflux and pull-request builds. Handbook: [`docs/src/servers/bihar.md`](docs/src/servers/bihar.md).
- **karnataka** — Bluefin, `100.66.158.127`. The only k3s **server** (embedded etcd), with KubeVirt, ARC runners (`tuna-ci`), Konflux, Pipelines-as-Code, Corral and front-door. Runs hive-lite: the `school` spoke as a user service, the `reef` spoke in namespace `hive-lite`. Handbook: [`docs/src/servers/karnataka.md`](docs/src/servers/karnataka.md).
- **Cluster changes go through git.** Flux applies [tuna-os/cluster](https://github.com/tuna-os/cluster) (public) and the private `hanthor/home-cluster`. Do not `kubectl apply` what they manage. Host files (k3s `config.yaml`, firewall) stay in `home-k3s/` here.
- **spindle** — Oracle A1 VM in `eu-frankfurt-1` (2 OCPU, ARM): Matrix (Spindle + built-in OIDC), LiveKit, Caddy (public `92.5.82.232`, still routes the old hive names, which answer 502) and the OMP auth broker. The hive failover coordinator is still installed, on hold. Kit/runbook: [`docs/src/servers/spindle-vps/`](docs/src/servers/spindle-vps/README.md); Oracle API key/config in Bitwarden. Cloudflare DNS failover is manual, not automatic.
- **punjab** — was a KubeVirt VM on karnataka (`corral-vms/punjab`, `100.103.187.46`, user `ubuntu`), the agent box. **Not running:** on 2026-12-22 the cluster had no such VM and its tailnet node had been offline for 6 days. The EC2 instance before it, `punjab-aws-retired`, was terminated and its root volume and snapshots deleted 2026-10-29.
- **Hives** — off, history: [`docs/src/servers/hives.md`](docs/src/servers/hives.md) and [`docs/src/cluster/hive.md`](docs/src/cluster/hive.md) (source in `hives/`). Do not start them.
- **k3s** — [`docs/src/servers/home-k3s.md`](docs/src/servers/home-k3s.md). Fresh k3s on these hosts needs the firewalld rules there (cni0 → internal, pod→kubelet 10250, `k3s-pod-egress` policy).

**Retired** (history only; see the [archive](docs/src/archive/talos-k8s.md)): the home Talos cluster (same hardware, replaced by k3s), the AWS Talos cluster (`eu-north-1`, terminated 2026-10-25, final AWS deletion 2026-10-29; configs `~/.kube/config-aws-migration` / `~/.talos/config-aws-migration` kept as recovery material; handbook [`docs/src/servers/aws-k8s/cluster.md`](docs/src/servers/aws-k8s/cluster.md)), and the Hetzner VPSes `matrix` / `telengana` (**nothing on them may be restarted** — see the [cutover runbook](docs/matrix-cutover-runbook.md)). Native units' shared library skips `matrix` and `telengana` before unit work to protect these hosts; do not rely on that guard as authorization to change or restart them.

## Core commands

```bash
just apply              # Local apply with Bitwarden secrets (most common)
just apply-remote HOST  # Apply to a single remote, forwarding BW session over SSH
just apply-all          # Apply in parallel to all online Tailscale-reachable hosts
just apply-tags TAGS    # Subset apply, e.g. `just apply-tags kube,shell`
just check              # Native inspection; coverage is subject to integration verification
just lint               # YAML lint and native unit shell checks
just doctor             # Health-check local machine; `doctor-fleet` does all hosts
just inventory          # nmap LAN + Tailscale crosswalk → table of who's on
just seed-kube          # Overwrite BW notes kubeconfig/talosconfig with ~/.kube/config + ~/.talos/config (see below)
just onboard NAME TYPE  # Register a new machine in inventory.yml
just add-machine NAME   # Onboard + bootstrap an already-reachable machine via SSH
```

## Native configuration

`just apply*` invokes `scripts/run-units.sh`, which runs `units/` in prerequisite stages via mise, with a sequential fallback. It selects units by the wrapper's tag map and honors each unit's own platform, profile and host-variable gates. See [`docs/src/units.md`](docs/src/units.md).

- Apply recipes resolve and sync Bitwarden; unit helpers use `BW_SESSION` or `/tmp/bw_session` noninteractively, and honor `--no-secrets`.
- The `kube` unit provisions the Karnataka K3s default on active Linux/macOS computers, including servers and Termux, while preserving historical Talos recovery configs. Offline clients need a secret-enabled apply when reachable. Hosts with their own cluster contexts opt out (`skip_kube`, e.g. bihar).
- `ssh-keys` and `ssh-mesh` handle key lifecycle and authorization. `home/` is the chezmoi source for shell, Git, Neovim and Atuin config.

Groups in `inventory.yml`, `skip_*` flags and `machine_profile` influence individual units. See [`docs/src/roles/`](docs/src/roles/) for component references.

## Kubeconfig + Talos secrets

The active K3s note is **`kubeconfig-karnataka-k3s`**: it seeds `~/.kube/config-karnataka-k3s`, merges into `~/.kube/config`, and selects context `karnataka-k3s` at `https://100.66.158.127:6443`. All configs contain cluster PKI; keep them private. Historical home notes `kubeconfig` / `talosconfig` seed `~/.kube/config-home-talos` / `~/.talos/config`; AWS notes `kubeconfig-aws-migration` / `talosconfig-aws-migration` retain their separate recovery files. `just apply-tags kube` retrieves these notes; `just seed-kube` only seeds the historical home notes from `config-home-talos` and talosconfig, never the merged K3s default. See [`docs/src/roles/kube.md`](docs/src/roles/kube.md). Bihar opts out via `skip_kube`; its `~/.kube/config` still holds the contexts of its former cluster (`bihar`, `its1`, `wds1`).

`talos-k8s/.gitignore` excludes `controlplane.yaml`, `worker.yaml`, and `talosconfig` from git.

## Home k3s (replaces the Talos cluster)

No Talos anywhere now. One k3s v1.36.5 cluster over the tailnet (flannel on `tailscale0`, traefik/servicelb disabled): karnataka is the server, bihar an agent. **Do not run `home-k3s/bihar/install-host.sh`**: it installs the separate server bihar had before 2026-12-19. karnataka's AMD GPU is exposed through `amdgpu-device-plugin.yaml`. The [k3s handbook](docs/src/servers/home-k3s.md) covers design and firewalld; etcd and restore are in tuna-os/cluster [`docs/control-plane.md`](https://github.com/tuna-os/cluster/blob/main/docs/control-plane.md). The former Talos cluster handbook is archived under [`docs/src/archive/`](docs/src/archive/talos-k8s.md) as recovery reference; don't apply its instructions to the current nodes.

## TunaOS AWS account

**Active since 2026-12-22, by the owner's decision, paid from AWS open source credits. Do not delete these as leftovers:**

- CloudFormation stack `runs-on` in `us-east-2`: RunsOn build runners for the tuna-os GitHub org, with its two S3 buckets and the SSM parameter `/runs-on/license-key`.
- CloudFormation stack `tuna-os-budget-alerts` in `us-east-1`: two budgets that send mail and stop nothing.
- One Kiro Power seat for hive-lite, through IAM Identity Center in `us-east-1`.

Guide, commands and undo: tuna-os/ci [`runs-on-aws.md`](https://github.com/tuna-os/ci/blob/main/docs/runs-on-aws.md) and [`aws-setup-commands.md`](https://github.com/tuna-os/ci/blob/main/docs/aws-setup-commands.md). Anything else that costs money in this account needs the owner's yes.

**The earlier fleet deployment, retired 2026-10-29:**

- The old punjab AWS instance is terminated, its root volume and five recovery snapshots are deleted, and the EIP was previously released. The `runs-on` stack of that time and its S3 buckets are also gone; today's stack of the same name is new.
- **Do not recreate the old fleet infrastructure.** The tracked `aws/` OpenTofu root module, deployment recipes and legacy AWS node helper were removed. Git commit `dcbbfbc` retains historical source; restoring it is an explicit paid-infrastructure decision, not drift repair.
- The fleet-backups bucket and every object version, including Postgres exports and Talos-PKI-bearing state, were deleted after the owner confirmed the applications were migrated and those backups unnecessary. The new archival transfer was canceled and its temporary copies removed. Do not claim a new complete off-AWS archive exists.
- Existing private local artifacts and Bitwarden historical notes were not swept or published. Old IAM access keys for the three deleted fleet users no longer work. Do not print credentials, state or raw kubeconfigs.
- The current deletion receipt is `~/backups/aws-final-retirement-20261029T015927Z/completion.json` on Punjab. The older root-only cutover receipt records the October 28 stop/EIP release, not current AWS resource state.
- AWS account defaults/service-linked roles remain, and the Kiro subscriptions of that time were canceled and expired at October month-end. Delayed/final charges can still appear; do not promise a zero-dollar invoice. See the [AWS handbook](docs/src/servers/aws/README.md).

## Automation (bots)

Renovate opens PRs here. The hanthor hive that also did is off, and hive-lite covers only `tuna-os/*`. master is protected (CI + code-owner review, admin bypass). `.github/CODEOWNERS` is deny-by-default with carve-outs for paths that never run on the fleet (docs, tests, talos-k8s, pi skills, dep manifests) — only those auto-merge. See [`docs/src/automation.md`](docs/src/automation.md). Don't widen the carve-outs to anything the fleet timer executes.

## Don'ts

- **Don't commit `talosconfig`, `controlplane.yaml`, `worker.yaml`, or `~/.kube/config`.** `talos-k8s/.gitignore` covers the first three; the kubeconfig isn't in the repo path at all.
- **Don't reintroduce NetBox.** LAN inventory comes from `just inventory`.
- **Don't add files to `karnataka/`** — that directory was deleted in cleanup. Workstation-specific config goes in `host_vars/karnataka.yml`; k3s manifests and kits go in `home-k3s/<host>/`. `talos-k8s/` is archived — don't add to it.
- **Don't rely on host sudo in automated/pi sessions** — `sudo -v` doesn't carry over across TTYs.
- **This repo is public.** Secrets flow through Bitwarden only — never hardcode credentials.
- **Don't commit tofu state, plans or `aws/terraform.tfvars`.** `aws/.gitignore` covers them.

## References

- [`docs/src/fleet.md`](docs/src/fleet.md) — every host: live, intermittent, retired
- [`docs/src/servers/hives.md`](docs/src/servers/hives.md) — hive hosting + failover (history)
- [`docs/src/servers/home-k3s.md`](docs/src/servers/home-k3s.md) — the k3s cluster
- [`docs/src/archive/`](docs/src/archive/talos-k8s.md) — retired Talos cluster handbooks
- [`docs/src/roles/`](docs/src/roles/) — component references
- [`docs/src/bitwarden.md`](docs/src/bitwarden.md) — BW vault structure
- `Justfile` — every task recipe; `just --list` for a menu
- `inventory.yml`, `scripts/run-units.sh`, `mise.toml` — fleet inventory and unit entrypoints
