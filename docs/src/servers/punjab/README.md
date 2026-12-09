# Punjab

Headless agent and development box, and the fleet's Ansible host. Since
2026-10-27 it is a **KubeVirt VM on [karnataka](../karnataka.md)**. The EC2
instance it replaced (tailnet node `punjab-aws-retired`, `100.78.73.8`) was last seen on 2026-10-28.
See [EC2 history](#ec2-history-retired).

| | |
|---|---|
| Runs on | karnataka k3s, `corral-vms/punjab` (VM created 2026-10-27) |
| Resources | 12 cores, 24 Gi of RAM, 500 Gi root PVC (`punjab-root`, local-path on karnataka) |
| OS | Ubuntu 24.04 LTS |
| Tailnet | `punjab` / `100.103.187.46` |
| Access | `ssh ubuntu@punjab` (there is no `james` user). For the VM console, run `virtctl console -n corral-vms punjab` from a host that has karnataka's kubeconfig |

## Role

- Agent host: Claude Code, OMP and Codex sessions in tmux. Most git worktrees
  are in `~/dev`.
- `kubectl` against karnataka's k3s: `~/.kube/config`.
- Hive fork builds: `~/dev/hive-v6-port` (`tuna-os/hive`, deploy branches). The
  amd64 binary that bihar and karnataka run was built here. See [Hives hosting](../hives.md).
- `sccache.service` (user) is a shared compiler cache for cargo builds.
- The **Kiro Crew gateway is retired**: `kirocrew.service` is masked.

## Disk

On 2026-11-18 `/` was **96% full (19 GB free)**. `~/dev` used 156 GB. Delete
stale worktrees under `~/dev` and `~/tuna-wt` before you make the PVC larger.

That cleanup is now automated by **disk-guard** (`disk_guard_enabled: true`
in this host's vars; see the [systemd role doc](../../roles/systemd.md#disk-guard)).
A user timer runs it every 30 minutes; it removes only worktrees it can
prove are safe — clean, fully pushed, no tmux pane or process inside,
untouched for two weeks (less as the disk gets fuller) — plus old tool
caches and conservative podman prunes, and it pages via ntfy only if the
disk is still ≥94% after everything safe is gone. Check on it with:

```bash
systemctl --user status disk-guard.timer
journalctl --user -u disk-guard.service        # what it did, and why it kept the rest
cat ~/.local/state/disk-guard/last-run.json     # last run summary
~/.local/bin/disk-guard.py --dry-run            # what it would do right now
touch ~/.config/disk-guard/disabled             # stop it without an apply
```

## DNS

On 2026-12-09 every agent session on Punjab stalled: the box resolves all
public names through one upstream, the k3s cluster's CoreDNS, and that path
failed intermittently all day (166 `EAI_AGAIN` errors in the session logs).
Memory pressure had also SIGKILLed systemd-resolved itself that morning.
The fix, codified in the systemd role (`dns_resilience_enabled: true` in
this host's vars; see the [systemd role doc](../../roles/systemd.md#dns-resilience)):

- fallback DNS (`1.1.1.1`, `8.8.8.8`, `9.9.9.9`) for systemd-resolved,
- `OOMScoreAdjust=-900` on the resolver so a build spike can't kill it,
- a `dns-watchdog` timer every 2 minutes that restarts the resolver after
  two consecutive failed probes of `api.anthropic.com` and `github.com`.

Check on it with `resolvectl status`, `systemctl status dns-watchdog.timer`,
and `journalctl -t dns-watchdog`.

## Memory

The stock 2 GiB swapfile was the other half of the 2026-12-09 incident:
parallel container builds exhausted swap, and the resulting global OOM
kills took the user session manager and (separately) systemd-resolved.
The systemd role's swapfile block keeps `/swapfile` at 8 GiB
(`swapfile_enabled: true`, `swapfile_size_gb: 8` in this host's vars),
applied live the same day with James's approval. Check with
`swapon --show` and `free -h`.

## Dependencies

punjab is a VM on karnataka. When karnataka restarts or k3s restarts its VMs,
punjab also restarts, and the agent tmux sessions stop.

## Ansible notes (`host_vars/punjab.yml`)

- `skip_proxy: true`: there is no podman on stock Ubuntu, so there is no Caddy quadlet.
- Not a desktop: no GNOME, flatpak or browser roles.
- `syncthing` runs only if its brew binary exists.

## EC2 history (retired)

From 2026-08 to 2026-10, punjab was an EC2 `t3.large` in `us-east-1`, the
Ansible host of the TunaOS AWS account ([AWS account](../aws/README.md)). It had
SSM break-glass access, daily DLM snapshots and Kiro Crew. It is described in
[`aws/punjab.tf`](https://github.com/hanthor/dotfiles/blob/master/aws/punjab.tf).
Its tailnet node is now `punjab-aws-retired`. Before you delete the instance and
its snapshots, confirm that the VM has all the data.
