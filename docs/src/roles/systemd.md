# systemd services

`units/system-services.sh` and `units/laptop-services.sh` manage system and user services. Both skip Termux, `skip_systemd: true`, and retired `matrix`/`telengana`. They fail before touching services if an existing host variables file is unreadable, rather than assuming default host settings. They do not need vault secrets. System Podman configuration requires root or noninteractive `sudo -n`; user services require a working user systemd manager.

When `/usr/bin/podman` exists, system-services creates the `podman` group, adds the current user, installs a socket drop-in with group access (0660), and enables `podman.socket`. It restarts an already-active socket only when the drop-in changed. This applies to laptops too.

For non-laptops, system-services renders `units/system-services/` templates for the user `dotfiles-update` service and timer and the Atuin daemon, then enables the timer and daemon. It enables user linger through root or noninteractive `sudo -n` so the timer can run without an interactive login. Check mode reports missing linger without changing it. For `is_laptop: true`, laptop-services instead deploys the login-triggered update service and Atuin daemon, removes an obsolete update timer, and respects `dotfiles_auto_update`. The update uses `just apply-nosecrets`. Both services resolve `just` and `atuin` through their configured PATH, allowing system packages on musl as well as Homebrew. Switching laptop classification removes the previous managed update-service enablement link without deleting unrelated custom links. Check mode reports that removal without making it.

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

### Failure alerts, disk check/guard, DNS resilience, swapfile — wiring pending

These arrived on master as Ansible `systemd` role features (#409, #472,
#473) while this branch was replacing Ansible with units. Their scripts and
unit templates are preserved in the tree (`units/laptop-services/*.py|sh`,
`units/system-services/*.j2`) and covered by tests, but **no unit deploys
them yet** — that wiring is a known gap to close after the merge. Until
then, hosts that already have them (Punjab: disk-guard, dns-watchdog,
fallback DNS, 8 GiB swapfile) keep running the live-installed copies, and a
reprovision would not recreate them. Intended behavior, from the master-era
implementation:

- **notify-failure@**: units carry `OnFailure=notify-failure@%n.service`;
  the template runs `~/.local/bin/notify-failure <unit>`, posting
  `<host>: <unit> failed (result: …)` to ntfy (no journal lines — topics are
  guessable). The topic comes from `~/.config/notify-failure.env` (0600),
  written only on a secret-enabled apply from the Bitwarden Login item
  `ntfy-topic` (password field; server default `https://ntfy.sh`). With no
  env file the notifier logs to the journal and exits 0.
- **disk-usage-check**: 6-hourly timer; exits 1 (firing notify-failure)
  when a filesystem in `disk_check_paths` (default `/`, `/var`, `/home`) is
  over `disk_check_threshold` percent (default 90), skipping read-only and
  duplicate filesystems. `disk_check_enabled` defaults true.
- **disk-guard**: opt-in remediation sibling (`disk_guard_enabled`, default
  false — it deletes files; Punjab opts in). 30-minute timer, graduated
  tiers at 80/88/94%: provably-safe stale worktree removal (clean, pushed,
  no live tmux pane/process, staleness windows 14/7/3 days), regenerable
  cache trimming, conservative podman prunes. Exits 1 only when still
  critical after everything safe is gone. Removals are logged to the journal
  and `~/.local/state/disk-guard/removals.log`.
- **dns-resilience**: opt-in (`dns_resilience_enabled`, default false;
  Punjab opts in). Fallback DNS for systemd-resolved
  (`FallbackDNS=1.1.1.1 8.8.8.8 9.9.9.9`, split DNS untouched),
  `OOMScoreAdjust=-900` for the resolver, and a 2-minute watchdog timer
  that restarts systemd-resolved after repeated `getent` probe failures
  (default probes `api.anthropic.com`, `github.com`; 2 failures).
- **swapfile**: opt-in fixed-size swap file (`swapfile_enabled`, default
  false; Punjab: 8 GiB at `/swapfile`), resized only when the on-disk size
  differs, persisted in `/etc/fstab`. Resizing needs enough free RAM to
  drain the old swap — don't shrink swap on a loaded box.

Host variables keep their master-era names and defaults
(`disk_check_*`, `disk_guard_*`, `dns_*`, `swapfile_*`,
`dotfiles_update_upgrade`) so the eventual unit wiring reads the same
`host_vars` the Ansible role did.
