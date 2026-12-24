# What Replaced Ansible

Ansible left this repository on 2026-12-10 in
[#348](https://github.com/hanthor/dotfiles/pull/348), commit `750f6eb`. The goal is
[#343](https://github.com/hanthor/dotfiles/issues/343). To read the old code, use
`git show 750f6eb^:site.yml` or `git show 750f6eb^:roles/<role>/tasks/main.yml`.

`tests/test_ansible_exit.py` fails when an Ansible file, dependency or variable
comes back, or when a Renovate manager matches no file.

## Entrypoints, inventory and scheduling

| Before | Now |
|---|---|
| `site.yml` (role order, tags, `when:` gates) | `scripts/run-units.sh` (stages and tag map). Each unit has its own gates |
| `ansible-playbook` calls in the `Justfile` | The same recipes call `scripts/run-units.sh` |
| `--check` | `just check` (`UNITS_CHECK=1`) |
| `--skip-tags secrets` | `--no-secrets` |
| `-e upgrade=true` | `--upgrade`. No other `-e` variable has a replacement: use `host_vars/<name>.yml` |
| `ansible.cfg`, `requirements.yml`, `.ansible-lint`, fact cache | Removed. `units/lib.sh` detects the platform; CI runs shellcheck, yamllint and pytest |
| `inventory.yml`, `group_vars/`, `host_vars/` | The same files, read by `units/lib.sh`, `units/osquery_native_inventory.py`, `units/ssh-fleet.py` and `scripts/inventory_parser.py` |
| `is_desktop`, `is_laptop`, `machine_profile`, `skip_*` | The same variables, read by each unit |
| `bw_session` extra variable, `secrets_available` fact | `scripts/bw-resolve.sh`, then `BW_SESSION` in the environment. See [Bitwarden](bitwarden.md) |
| `bootstrap.sh` installed uv, Ansible and collections, then ran two plays | `bootstrap.sh` checks the reviewed registration, then runs the units twice: `--no-secrets`, then `--tags omp,secrets` |
| `bootstrap.sh` wrote the new host to the local inventory | `just onboard` / `just add-machine` open an inventory pull request. See [Onboarding](onboarding.md) |
| Daily timer or laptop login service from the `systemd` role | The same user units, from `units/system-services.sh` and `units/laptop-services.sh` |
| Renovate bumped the pins in the `omp`, `shell_fonts` and `bluefin_common` role tasks | It bumps the same pins in `units/omp.sh` (`ccleft` commit), `units/fonts.sh` (Nerd Font) and `units/bluefin.sh` (Inter, JetBrains Mono). See the note below |
| Phone push timer on himachal | `units/laptop-services.sh`; off now (`phone_apply_enabled: false` in `host_vars/himachal.yml`) |

From #348 until #343 was cleaned up, Renovate still looked in the deleted role files, so it
bumped none of these pins, and `ccleft` and two fonts were fetched from `latest`. A new pin
reaches new installs only: like the roles, `units/omp.sh` and `units/fonts.sh` skip an
installed copy.

## Roles

Every role in the tree just before the removal:

| Role | Replacement |
|---|---|
| `apk_packages` | `units/apk-packages.sh` |
| `bitwarden` | `scripts/bw-resolve.sh` and `bw_session` in `units/lib.sh` |
| `bluefin_common` | `units/bluefin.sh` |
| `browser_fxa` | `units/browser-fxa.sh` |
| `bst_dashboard` | `units/bst-dashboard.sh` |
| `flatpak` | `units/flatpak.sh` |
| `fleet_facts` | `units/fleet-facts.sh` |
| `forgejo_registry` | `units/forgejo-registry.sh` |
| `git` | chezmoi: `home/dot_gitconfig.tmpl`, applied by `units/chezmoi.sh` |
| `github` | `units/github.sh` |
| `gnome` | `units/gnome.sh` |
| `homebrew` | `units/homebrew.sh` |
| `kirocrew` | None. It served only punjab, which is retired |
| `kube` | `units/kube.sh` |
| `neovim` | chezmoi: `home/dot_config/nvim`, applied by `units/chezmoi.sh` |
| `omp` | `units/omp.sh` |
| `osquery` | `units/osquery.sh` |
| `pi` | No role. `roles/pi/files/` stays as the source of the omp skills that `units/omp.sh` copies |
| `pipewire_audio` | `units/pipewire-audio.sh` |
| `proxy` | `units/proxy.sh` |
| `retired_services` | `units/retired-services.sh` |
| `server_hardening` | `units/server-hardening.sh` |
| `shell_ai` | `units/shell-ai.sh` |
| `shell_atuin` | `units/atuin.sh`, with its config in chezmoi |
| `shell_dotfiles` | chezmoi: `home/`, applied by `units/chezmoi.sh` |
| `shell_fonts` | `units/fonts.sh` |
| `ssh_keys` | `units/ssh-keys.sh` |
| `ssh_mesh` | `units/ssh-mesh.sh` |
| `sshd` | `units/sshd.sh` |
| `sudo` | `units/sudo.sh` |
| `syncthing` | `units/syncthing.sh` |
| `systemd` | `units/system-services.sh`, `units/laptop-services.sh` and `units/resilience.sh` |
| `tailscale` | `units/tailscale.sh` |
| `tailscale_cert` | `units/tailscale-cert.sh` |
| `termux_packages` | `units/termux-packages.sh` |
| `zen_browser` | `units/zen-browser.sh` |

`units/beeper-login.sh` is newer and had no role.

## Names kept on purpose

These still say `ansible`, but nothing passes them to Ansible:

- **Inventory keys** such as `ansible_host`, `ansible_user`, `ansible_port` and
  `ansible_connection`. `scripts/tailnet.py`, `scripts/osquery-fleet.py` and
  `units/ssh-fleet.py` read them, and `just onboard` writes them. A new name would have to
  change in the inventory and all its readers at once, for no change in behavior.
- **Placeholders** such as `{{ ansible_facts['env']['HOME'] }}` in the `.j2` templates and unit
  defaults. The unit that installs the file replaces the exact text.
- **History** in comments, the archive and `talos-k8s/`.

An `ansible` formula that Homebrew installed earlier stays on the host: the units no
longer ask for it, but they do not remove it. Run `brew uninstall ansible` if you do not want it.

## Unsupported platforms

| Platform | State |
|---|---|
| macOS | Not a fleet platform. A few units have macOS branches (`kube`, `homebrew`), but `bootstrap.sh` uses Linux tools such as `hostnamectl` |
| musl (kerala, postmarketOS) | Supported in part: `apk` instead of Homebrew, and no osquery |
| Termux | Supported in part: no root, systemd, Homebrew, omp or osquery. The Android app manages Tailscale |
| CPUs other than x86_64 and aarch64 | No osquery |
| `matrix`, `telengana` | Never. `bootstrap.sh` and `units/lib.sh` refuse these retired hosts. Do not restart anything on them |
| The archived home Talos cluster | Never was managed from here by units; its files in `talos-k8s/` stay untouched |

## Not verified

The tests in `tests/` run units and `bootstrap.sh` with stub commands. CI also installs
osquery on real Ubuntu runners (x86_64 and ARM). That covers unit gates, failure isolation,
the registration check and the no-secrets path, not a whole machine. Not verified:

- **Clean laptop onboarding**, from a new install through `bootstrap.sh` and the first
  `just apply`.
- **Upgrade of each existing host** from its last Ansible apply, and that a second
  `just apply` changes nothing there. Hosts that were offline have not been checked.
- **Secret delivery on a new machine** with a real Bitwarden vault, for both `just apply` and
  `just apply-remote`.
- **`just check` on every platform**: that it finds every change and makes none.
- **postmarketOS and Termux** bootstrap on the real devices.

To verify a host, run `just apply` twice, then `just doctor`. Read the `SKIPPED` and
`PARTIAL` lines, and remove the item here when it passes.
