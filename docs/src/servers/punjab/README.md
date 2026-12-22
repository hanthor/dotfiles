# Punjab

> **Not running (2026-12-22):** the cluster has no `punjab` VM, and its tailnet
> node had been offline for 6 days. This page describes the VM as it was.

Punjab was the headless agent/dev VM on Karnataka. Matrix runs separately on the
[OCI spindle VPS](../spindle-vps/README.md).

## Active replacement

| | |
|---|---|
| Runs on | karnataka k3s, `corral-vms/punjab` (VM created 2026-10-27), local-path storage |
| Resources | 12 cores, 24 Gi of RAM, 500 Gi root PVC (`punjab-root`) |
| OS | Ubuntu 24.04 LTS |
| Tailnet | `punjab` / `100.103.187.46` |
| Access | `ssh ubuntu@punjab` (there is no `james` user). For the VM console, run `virtctl console -n corral-vms punjab` from a host that has karnataka's kubeconfig |

- `/etc/dotfiles-machine` is `punjab`. The guest keeps its own SSH host keys,
  machine ID and Tailscale identity; none were copied from EC2.
- The old EC2 tailnet node is named `punjab-aws-retired`.

The console-verified ED25519 host-key fingerprint is
`SHA256:4B/Ho1ZjG9yuA0nugLv0ss5ET2FuOp9iy+FwrfIeto8`.
Clients that remember EC2's key for `punjab` must verify this replacement key
before replacing that alias; do not disable strict host-key checking.
Vault-backed SSH key synchronization and authorized-key installation succeeded.
Himachal was offline during the final client-to-VM check, so that direction
was not exercised.

The manifest is [`vm-migrations/punjab.yaml`](https://github.com/hanthor/dotfiles/blob/master/vm-migrations/punjab.yaml).
Its cloud-init network data uses DHCPv4 only. The masquerade interface's MTU
is below IPv6's minimum; requesting DHCPv6 caused a network-online timeout
on reboot. Full VM startup and a subsequent in-guest reboot were exercised;
authenticated SSH, broker access and the enabled services returned afterward.

Karnataka and its local disk are now a dependency of this host. This is not
HA storage; losing Karnataka or that disk requires recovery from backups.

## Configuration and services

The canonical checkout is `~/.local/share/dotfiles`, deployed from
`feat/native-laptop-units` while [PR #348](https://github.com/hanthor/dotfiles/pull/348)
is under review. Native Bash units run through mise; no Ansible apply is used
by the replacement's update service. The user timer and Atuin daemon use
linger so they can run without an SSH login.
The real `just apply-nosecrets` completed successfully on the replacement;
secret-dependent setup reports partial/skipped rather than pretending to run.

- omp authenticates through the Spindle broker at `http://100.113.75.88:8765`.
  The obsolete shell override pointing at EC2 was removed by chezmoi adoption.
- Agent host: Claude Code, OMP and Codex sessions in tmux. Most git worktrees
  are in `~/dev`.
- `kubectl` against karnataka's k3s: `~/.kube/config`.
- Hive fork builds: `~/dev/hive-v6-port` (`tuna-os/hive`, deploy branches). The
  amd64 binary that bihar and karnataka run was built here. See [Hives hosting](../hives.md).
- `sccache.service` (user) is a shared compiler cache for cargo builds.
- Atuin history was subsequently merged with readable cloud, Kerala and raw
  shell history under the canonical Bitwarden key. Punjab, Karnataka and Kerala
  now sync successfully with 23,761 history entries. Prior keys, databases and
  opaque encrypted records remain backed up; see [Atuin recovery](../../roles/shell_atuin.md#historykey-recovery-2026-10-28).
- osquery's daemon, local report timer and fleet poll timer run on the VM.
  The temporary staging-hostname baseline is retained privately; a new baseline
  was accepted for the final `punjab` identity. Missing reporters on the reachable
  Karnataka and Himachal nodes were provisioned during validation.
- SSH password/root login is disabled by the native sshd hardening configuration.
- `skip_proxy: true` remains set; the VM is not a desktop.

**Kiro Crew is retired.** Its service is disabled/masked, the launcher and
fleet integration are removed, and its private recovery data is quarantined.
Kiro CLI and omp integrations are separate and remain available.

## Disk

On 2026-11-18 `/` was **96% full (19 GB free)**. `~/dev` used 156 GB. Delete
stale worktrees under `~/dev` and `~/tuna-wt` before you make the PVC larger.

That cleanup is automated by **disk-guard** (`disk_guard_enabled: true` in
this host's vars; see the [systemd doc](../../roles/systemd.md)). A user
timer runs it every 10 minutes; it removes only worktrees it can prove are
safe — clean, fully pushed, no tmux pane or process inside, untouched for
two weeks (less as the disk gets fuller) — plus old tool caches and
conservative podman prunes, and it pages via ntfy only if the disk is still
≥94% after everything safe is gone. Check on it with:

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
The fix (`dns_resilience_enabled: true` in this host's vars; see the
[systemd doc](../../roles/systemd.md)):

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
`/swapfile` is kept at 8 GiB (`swapfile_enabled: true`,
`swapfile_size_gb: 8` in this host's vars), applied live the same day with
James's approval. Check with `swapon --show` and `free -h`.

## Preserved migration data

`/srv/punjab-migration/` is root-only and contains:

- `source-system/`: the EC2 system-state recovery copy, not a replacement for
  the VM's live networking, machine identity or system directories.
- `guest-original-home/`: the pre-cutover guest home.
- `kirocrew-retired/`: quarantined application data/runtime files.
- `terminal-recovery.tgz`: five tmux panes' scrollback, working-directory
  inventory and the former user crontab. Existing processes cannot move live.
- `runs-on-retirement/`: private runner stack/configuration/secret recovery
  material and retention evidence. Never publish these files.

The old home copy is now `/home/ubuntu`; Homebrew is `/home/linuxbrew`.
The old source checkout, including its branch and uncommitted work, is retained
at `~/.local/share/dotfiles-ec2-recovery`. Its four modified tracked files were
also copied into the active checkout. Other old temporary worktrees remain
in the system recovery copy; their original absolute Git paths may need repair
before reuse.

## Final AWS retirement (2026-10-29)

The owner approved deletion after confirming the applications had migrated.
Former EC2 `i-085690e02ca98c95a` is now **terminated**; root volume
`vol-09fdb248c28e850ca`, five snapshots and all three AWS S3 buckets/versions
were deleted. The proposed archive of old Hive/Spindle backups was canceled
and its new temporary copies removed. Existing local migration data above,
Atuin archives and live VM data were not deleted.

Final API verification found no nonterminated EC2, EBS volumes, owned snapshots,
Elastic IPs, nondefault VPCs or DLM policies in any of the 17 enabled regions.
Karnataka remained `Ready` and `corral-vms/punjab` remained `Running`.
Private deletion evidence is at
`~/backups/aws-final-retirement-20261029T015927Z/completion.json`.
The [AWS handbook](../aws/README.md) records exact resource scope, remaining
account defaults and final-billing caveats. Deployment recipes/module are
removed; do not restore archived AWS source as routine configuration drift.

### Earlier cutover history

From 2026-08 to 2026-10, punjab was an EC2 `t3.large` in `us-east-1`. At the
October 28 cutover, EC2 was initially stopped and recovery storage was
retained. `punjab-aws-cutover.service` succeeded at 19:27:15 UTC and released
EIP `eipalloc-00f40f76478a3ea02` before logging out of AWS. The root-only
`/srv/punjab-migration/aws-cutover-receipt.json` retains that journal-backed
history; a later check-only authentication failure is separate. Those records
must not be read as evidence that the now-deleted instance/storage still exist.
