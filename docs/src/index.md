# Dotfiles Fleet Handbook

Native-unit dotfiles and infrastructure for a personal fleet. Three distinct concerns live here:

1. **Workstation config** — shells, packages, browser, SSH, Tailscale, kubeconfig, GNOME, and more
2. **Home servers** — bihar and karnataka (Bluefin + k3s, linked by KubeStellar); the hives run on bihar with karnataka as standby. The [Talos manifests](archive/talos-k8s.md) are archived
3. **Hosted infrastructure** — OCI spindle (Matrix, public front door, hive failover coordinator) and the retired AWS account; the AWS Talos cluster is terminated

Current state of every host: **[Fleet status](fleet.md)**.

> **This handbook is public.** It covers architecture, decisions and runbooks.
> Never put secrets in it. Fleet addresses live in inventory or come from
> `just inventory`; service runbooks may document public endpoints.

## Quick Start

```bash
# Apply to local machine (most common)
just apply

# Apply specific tags only
just apply-tags kube,shell

# Apply to a remote machine
just apply-remote himachal

# Request native inspection (coverage is subject to integration verification)
just check

# Lint YAML and native unit shell scripts
just lint
```

## Machine Fleet

Fleet hosts, from `inventory.yml`:

| Machine | Group | Type | Role |
|---------|-------|------|------|
| kanpur | desktop | Laptop | Portable workstation |
| himachal | desktop | Laptop | Portable workstation |
| dilli | desktop | Desktop | Secondary workstation |
| kerala | desktop | Mobile | postmarketOS ARM device |
| mumbai | desktop | VM | Debian VM on the phone, `machine_profile: cli-only` |
| punjab | server | VM | Agent box, KubeVirt VM on karnataka |
| bihar | desktop | Server | Home server: active hive host, KubeStellar hub |
| goa | server | Server | [Raspberry Pi 5](https://www.raspberrypi.com/products/raspberry-pi-5/) ARM server |
| vm | server | VM | Local dev VM |
| termux | termux_hosts | Phone | Raw Termux/Android layer |
| test-fleet-fedora, test-fleet-node2 | test_fleet | VM | KubeVirt test VMs (`vm-test`) |
| matrix | vps | VPS | **Retired** — see the cutover runbook |
| telengana | vps | VPS | **Retired** — see the cutover runbook |

Outside this inventory:

- [Spindle](servers/spindle-vps/README.md) — OCI Frankfurt VPS: Matrix, LiveKit, the Caddy front door for the hives, and the [hive failover](servers/hives.md) coordinator.
- The [AWS Talos cluster](servers/aws-k8s/cluster.md) was terminated on 2026-10-25, and the home Talos cluster was replaced by k3s ([archive](archive/talos-k8s.md)).

The `llm` group is dormant (commented out in `inventory.yml`).

## Native units

`just apply*` runs the [native units](units.md) via `scripts/run-units.sh`.
Prerequisites run in stages; independent units can run concurrently via mise,
with a sequential fallback. `just apply-tags <tag>` selects units from the
wrapper's tag map, while `just apply-nosecrets` disables unit vault access.
Unit-specific platform, profile and privilege gates still apply.

The retired `matrix` and `telengana` VPSes remain powered on for burn-in.
The shared unit library skips them; **nothing on either host may be restarted**.
See the [cutover runbook](../matrix-cutover-runbook.md).
