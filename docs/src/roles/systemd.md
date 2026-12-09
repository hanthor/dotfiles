# systemd

**Tags:** `services`, `systemd`  
**Secrets needed:** Optional (`ntfy-topic`, for failure alerts)  
**Runs on:** All machines

Deploys systemd user services and timers for background tasks.

## Services Deployed

### dotfiles-update

Keeps the dotfiles repo up to date automatically.

- **Desktops/servers:** Daily timer (`dotfiles-update.timer`)
- **Laptops:** Runs on login via `graphical-session.target` (no timer)

The service runs `just apply-nosecrets`. That recipe runs `git pull --ff-only`
and then applies the current checkout even if the pull failed. A failed pull
is not hidden: the recipe records it in `~/.cache/dotfiles/last-apply.json`
(label `apply-nosecrets+pull-failed`, field `pull_exit_code`) and exits
non-zero. `just doctor` then reports it and the unit's failure notifier fires.

**Nightly package upgrade.** On the daily timer (non-laptops),
`dotfiles_update_upgrade: true` (the default) runs `brew update` and
`brew upgrade` before the apply, and adds `-e upgrade=true` to the apply.
Brew is upgraded first because Ansible is itself a brew formula and must not
be replaced while the play is running. With `-e upgrade=true` set, the flatpak
role runs `flatpak update --system`, and the homebrew role's own
`brew upgrade` finds nothing left to do. The
flatpak update needs passwordless sudo; without it the task fails and the
apply ignores the failure. The laptop login run never upgrades. To opt a host
out, set `dotfiles_update_upgrade: false` in its `host_vars`. `just update-all`
is the manual equivalent.

### notify-failure@ (failure alerts)

Every unit this role deploys (`dotfiles-update`, `atuin-daemon`,
`phone-apply`, `system-mitigator`, `disk-usage-check`) has
`OnFailure=notify-failure@%n.service`. The template unit runs
`~/.local/bin/notify-failure <unit>`, which posts
`<host>: <unit> failed (result: …)` to ntfy. The message does not include
journal lines, because ntfy topics are guessable. To read the details, run
`journalctl --user -u <unit>`.

The topic comes from `~/.config/notify-failure.env` (mode 0600), which holds
`NTFY_TOPIC` and `NTFY_SERVER`:

- The role writes this file only on an apply with an unlocked vault (not the
  nightly `--skip-tags secrets` run). It takes the topic from the
  **password** field of the Bitwarden Login item `ntfy-topic`
  (`notify_failure_bw_item`). The server is `notify_failure_ntfy_server`
  (default `https://ntfy.sh`).
- If the item is missing or empty, an existing file is left as it is.
- If there is no file, the notifier writes the failure to the journal and
  exits 0. It also exits 0 when the post fails, so the notifier never becomes a
  second failed unit.

To test the notifier, run `systemctl --user start notify-failure@test.service`.

### disk-usage-check

A timer that runs every 6 hours. It runs
`~/.local/bin/disk-usage-check.py <threshold> <paths>`, which exits 1 when a
filesystem in `disk_check_paths` (default `/`, `/var`, `/home`) is more than
`disk_check_threshold` percent full (default 90). Exit 1 triggers
notify-failure. Read-only mounts are skipped (on bootc hosts the composefs
root always reads 100%), and so is a second path on a filesystem that was
already checked. To remove the timer, set `disk_check_enabled: false`.

### disk-guard

The remediation sibling of disk-usage-check, opt-in per host
(`disk_guard_enabled`, fleet default `false` — it deletes files). A timer
runs `~/.local/bin/disk-guard.py` every 30 minutes. It acts in graduated
tiers as the filesystem holding `$HOME` fills (defaults 80/88/94%):
routine `git worktree prune` and size reporting; then removal of
*provably safe* stale worktrees (clean tree, every commit pushed or
contained elsewhere, no tmux pane or process inside, untouched for
14 days — 7 at tier 2, 3 at tier 3), age-trimming of regenerable caches
(pip, uv, npm, go-build, Homebrew, sccache), `git gc` on idle repos and
conservative podman prunes (dangling images, then stopped containers and
unused images, unused volumes only at tier 3); at tier 2 also old `/tmp`
files, the user journal and the trash. The safety proofs are never
relaxed at any tier, and removal goes through `git worktree remove`
without `--force` so git re-checks dirtiness itself. It exits 1 — and so
fires notify-failure — only when the disk is still at tier 3 after
everything safe is gone. Every removal is logged to the journal and to
`~/.local/state/disk-guard/removals.log`; the last run's summary is in
`~/.local/state/disk-guard/last-run.json`.

Run it by hand with `~/.local/bin/disk-guard.py --dry-run` to see what it
would do. To disable it without an apply:
`touch ~/.config/disk-guard/disabled`. To remove it entirely, set
`disk_guard_enabled: false` and apply.

### dns-resilience

Punjab resolves every public name through one upstream — the k3s cluster's
CoreDNS — with no fallback. On 2026-12-09 that path failed intermittently
all day (166 `EAI_AGAIN` errors in the agent session logs), stalling every
Claude Code session on the box; memory pressure had also SIGKILLed
systemd-resolved itself that morning. Three opt-in pieces
(`dns_resilience_enabled`, fleet default `false` — it changes system DNS
behaviour and restarts the resolver), all applied live on Punjab the same
day and codified here so a reprovision keeps them:

- **Fallback DNS**: `/etc/systemd/resolved.conf.d/90-fallback-dns.conf`
  sets `FallbackDNS=1.1.1.1 8.8.8.8 9.9.9.9`, used only when the cluster DNS
  stops answering. Split DNS is untouched: `cluster.local` and tailnet names
  still resolve through their own servers.
- **OOM protection**: `/etc/systemd/system/systemd-resolved.service.d/oom-protect.conf`
  sets `OOMScoreAdjust=-900`, so a build spike can't kill the resolver.
- **Watchdog**: a system timer runs `/usr/local/bin/dns-watchdog` every 2
  minutes. It resolves the probe hosts (`dns_watchdog_probes`, default
  `api.anthropic.com` and `github.com`) the way applications do, via
  `getent`; if any probe fails to resolve `dns_watchdog_max_failures`
  times in a row (default 2), it restarts systemd-resolved and logs the
  restart to the journal (tag `dns-watchdog`).

Check on it with:

```bash
resolvectl status                      # fallback DNS listed under Global
systemctl status dns-watchdog.timer
journalctl -t dns-watchdog             # probe failures and restarts
systemctl show systemd-resolved -p OOMScoreAdjust
```

To remove it entirely, set `dns_resilience_enabled: false` and apply (this
also removes the drop-ins, returning DNS to the single-upstream setup).

### swapfile

Keeps a swap file at a fixed size (`swapfile_enabled`, fleet default
`false`; `swapfile_path` default `/swapfile`, `swapfile_size_gb` default
8). Punjab shipped with a 2 GiB swapfile, and on 2026-12-09 swap
exhaustion during parallel container builds caused global OOM kills — the
incident behind the dns-resilience work above. The role resizes the file
only when its on-disk size differs from the configured size (swapoff,
reallocate, mkswap, swapon), keeps it active, and persists it in
`/etc/fstab`. Resizing needs enough free RAM to drain the old swap, which
the task does not check — don't shrink swap on a loaded box.

### atuin-daemon

Keeps [Atuin](https://atuin.sh/) shell history synced in the background.

### Podman socket (conditional)

If podman is installed:
- Creates the `podman` group
- Adds the user to the group
- Configures the podman socket for group access (mode 0660)
- Enables and starts `podman.socket`

### system-mitigator (himachal only)

A Python daemon that monitors for Lenovo EC firmware bugs:
- Detects false `BD_PROCHOT` signals that lock CPU cores to 400 MHz
- Watches for `systemd-journald` watchdog loops
- Sends desktop notifications when issues are detected

## Notes

- The `dotfiles-update.timer` on laptops is removed during the laptop-specific path
- All services run as user-level systemd units (no root needed)

## Variables

| Variable | Default | Purpose |
|---|---|---|
| `dotfiles_update_upgrade` | `true` | Nightly run upgrades brew + flatpak packages |
| `notify_failure_bw_item` | `ntfy-topic` | Bitwarden Login item whose password is the ntfy topic |
| `notify_failure_ntfy_server` | `https://ntfy.sh` | ntfy server |
| `disk_check_enabled` | `true` | Deploy the disk-usage-check timer |
| `disk_check_threshold` | `90` | Alert above this percent used |
| `disk_check_paths` | `/`, `/var`, `/home` | Filesystems to check |
| `disk_guard_enabled` | `false` | Deploy the disk-guard remediation timer (opt-in) |
| `disk_guard_roots` | `~/dev` | Directories scanned for git repos/worktrees |
| `disk_guard_tier1_percent` | `80` | First remediation tier |
| `disk_guard_tier2_percent` | `88` | Second remediation tier |
| `disk_guard_tier3_percent` | `94` | Emergency tier; still full after it → alert |
| `disk_guard_stale_days` | `14` | Worktree staleness window at tier 1 (7 / 3 at tiers 2 / 3) |
| `disk_guard_cache_days` | `30` | Age cutoff for cache trimming |
