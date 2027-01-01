# systemd services

`units/system-services.sh` and `units/laptop-services.sh` manage system and user services. Both skip Termux, `skip_systemd: true`, and retired `matrix`/`telengana`. They fail before touching services if an existing host variables file is unreadable, rather than assuming default host settings. They do not need vault secrets. System Podman configuration requires root or noninteractive `sudo -n`; user services require a working user systemd manager.

When `/usr/bin/podman` exists, system-services creates the `podman` group, adds the current user, installs a socket drop-in with group access (0660), and enables `podman.socket`. It restarts an already-active socket only when the drop-in changed. This applies to laptops too.

For non-laptops, system-services renders `units/system-services/` templates for the user `dotfiles-update` service and timer and the Atuin daemon, then enables the timer and daemon. It enables user linger through root or noninteractive `sudo -n` so the timer can run without an interactive login. Check mode reports missing linger without changing it. For `is_laptop: true`, laptop-services instead deploys the login-triggered update service and Atuin daemon, removes an obsolete update timer, and respects `dotfiles_auto_update`. The update uses `just apply-nosecrets`. Both services resolve `just` and `atuin` through their configured PATH, allowing system packages on musl as well as Homebrew. Switching laptop classification removes the previous managed update-service enablement link without deleting unrelated custom links. Check mode reports that removal without making it.

A non-laptop with `identity_check: true` (karnataka) also gets the `identity-check` service and timer: see [identity monitoring](../servers/identity-monitoring.md).
With `stalwart_backup: true` (karnataka) it gets the nightly [Stalwart backup](../servers/stalwart-backup.md) and its check.

On himachal, laptop-services also deploys `units/laptop-services/system-mitigator.py` and its user service. Unless `phone_apply_enabled: false`, it deploys a timer and service that archive the tracked checkout and run native units with `--no-secrets` independently over SSH on `termux` and `mumbai`. Unreachable phones do not fail that service. Disabling phone apply removes the timer and service.

### dotfiles-update

The service runs `just apply-nosecrets`. That recipe applies the current
checkout even if `git pull --ff-only` failed, but records the failure in
`~/.cache/dotfiles/last-apply.json` (label `apply-nosecrets+pull-failed`,
field `pull_exit_code`) and exits non-zero, so `just doctor` and the unit's
failure notifier both see it.

**Nightly package upgrade.** On the daily timer (non-laptops),
`dotfiles_update_upgrade: true` (the default) adds `--upgrade` to the apply,
so the homebrew and flatpak units upgrade packages during the run. The laptop
login run never upgrades. To opt a host out, set
`dotfiles_update_upgrade: false` in its `host_vars`.

### Failure alerts, disk check/guard, DNS resilience, swapfile

`units/resilience.sh` deploys these (they arrived as Ansible systemd-role
features #409/#472/#473; scripts live in `units/laptop-services/`, unit
templates in `units/system-services/`). It runs after the parallel unit
stage so swapfile sizing cannot race `server-hardening` and its systemd
reloads do not interleave with the laptop/system service units. Check mode
(`UNITS_CHECK=1`) reports `would …` without mutating. Host variables keep
their master-era names and defaults (`disk_check_*`, `disk_guard_*`,
`dns_*`, `swapfile_*`).

- **notify-failure@** (every systemd host): units carry
  `OnFailure=notify-failure@%n.service` (dotfiles-update, atuin-daemon,
  disk-usage-check, disk-guard, system-mitigator); the template runs
  `~/.local/bin/notify-failure <unit>`, posting
  `<host>: <unit> failed (result: …)` to ntfy (no journal lines — topics are
  guessable). The topic comes from `~/.config/notify-failure.env` (0600),
  written only on a secret-enabled apply from the Bitwarden Login item
  `ntfy-topic` (password field; server default `https://ntfy.sh`, override
  `ntfy_server`). With the vault locked, `--no-secrets`, or the item absent,
  an existing env file is left untouched; with no env file the notifier logs
  to the journal and exits 0.
- **disk-usage-check**: 6-hourly user timer; exits 1 (firing notify-failure)
  when a filesystem in `disk_check_paths` (default `/`, `/var`, `/home`) is
  over `disk_check_threshold` percent (default 90), skipping read-only and
  duplicate filesystems. `disk_check_enabled` defaults true; opting out
  disables and removes the units.
- **disk-guard**: opt-in remediation sibling (`disk_guard_enabled`, default
  false — it deletes files; Punjab opts in with roots `~/dev`, `~/tuna-wt`).
  10-minute user timer, graduated tiers at 80/88/94%: provably-safe stale
  worktree removal (clean, pushed, no live tmux pane/process, staleness
  windows 14/7/3 days, `git worktree remove` without `--force`, never a main
  checkout), regenerable-cache trimming (allowlist only; at tier 3 trimmed
  to 1 day), conservative podman prunes (podman's not-in-use semantics;
  volumes and unused-image/build-cache prune only at tier 3). Exits 1 only
  when still critical after everything safe is gone. Removals are logged to
  the journal and `~/.local/state/disk-guard/removals.log`. Opting out
  disables and removes the units (the script and state stay).
- **dns-resilience**: opt-in (`dns_resilience_enabled`, default false;
  Punjab opts in). Installs, via root/`sudo -n`:
  `/etc/systemd/resolved.conf.d/90-fallback-dns.conf`
  (`FallbackDNS=1.1.1.1 8.8.8.8 9.9.9.9`, split DNS untouched;
  `dns_fallback_servers` overrides),
  `/etc/systemd/system/systemd-resolved.service.d/oom-protect.conf`
  (`OOMScoreAdjust=-900`), `/usr/local/bin/dns-watchdog`, and the system
  `dns-watchdog.service`/`.timer` (every 2 minutes; probes
  `api.anthropic.com`, `github.com` via `getent`, restarts
  systemd-resolved after `dns_watchdog_max_failures` (default 2) consecutive
  failed runs and posts a short ntfy alert using the notify-failure env
  file when readable). systemd-resolved is restarted only when a drop-in
  actually changed. A stale hand-installed `/usr/local/sbin/dns-watchdog.sh`
  is removed once the codified script/unit (same unit names) is in place.
- **swapfile**: opt-in fixed-size swap file (`swapfile_enabled`, default
  false; Punjab: 8 GiB at `/swapfile` via `swapfile_size_gb`), persisted in
  `/etc/fstab`. **Grow-only**: an existing file at/above the desired size is
  left alone (never shrinks); a smaller active file is drained
  (`swapoff`), extended, reformatted and re-enabled — but only when swap in
  use is under half of `MemAvailable`, otherwise the unit reports
  `PARTIAL` and leaves live swap alone. An existing inactive file is
  enabled only if it already has a swap signature; symlinks/non-regular
  files are refused.

Opting dns-resilience/swapfile back out leaves the installed drop-ins and
swapfile in place (removing fallback DNS or swap from under a running box
is worse than leaving them); remove those by hand if really wanted.
