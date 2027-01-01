import json
import subprocess
from pathlib import Path

import pytest
import yaml

from conftest import REPO, write_stub
from unit_helpers import calls


def setup_system_services(tmp_path, env, host, variables, podman):
    write_stub(Path(env["PATH"].split(":", 1)[0]), "loginctl", 'echo yes\n')
    repo = tmp_path / "repo"
    (repo / "host_vars").mkdir(parents=True)
    (repo / "host_vars" / f"{host}.yml").write_text(variables)
    (repo / "units").mkdir()
    (repo / "units/system-services").symlink_to(REPO / "units/system-services")
    units = tmp_path / "units"
    units.mkdir()
    (units / "lib.sh").symlink_to(REPO / "units/lib.sh")
    binary = tmp_path / "podman"
    if podman:
        binary.touch()
    dropin = tmp_path / "systemd/podman.socket.d"
    script = (REPO / "units/system-services.sh").read_text()
    script = script.replace("/usr/bin/podman", str(binary))
    script = script.replace("/etc/systemd/system/podman.socket.d", str(dropin))
    program = units / "system-services.sh"
    program.write_text(script)
    environment = {**env, "DOTFILES_DIR": str(repo), "DOTFILES_MACHINE": host, "STUB_STATE": str(tmp_path)}
    return program, environment, dropin


def run(program, env):
    return subprocess.run(["bash", str(program)], env=env, text=True, capture_output=True)


def systemctl_stub(bindir):
    write_stub(bindir, "systemctl", 'echo "$*" >> "$HOME/calls"\nif [ "$1" = is-active ]; then exit "${SOCKET_ACTIVE:-0}"; fi\n')


def test_nonlaptop_daily_timer_and_user_service_are_idempotent(stub_env, tmp_path):
    bindir, env = stub_env
    systemctl_stub(bindir)
    program, env, _ = setup_system_services(tmp_path, env, "server", "dotfiles_update_delay_seconds: 45\n", False)
    result = run(program, env)
    assert result.returncode == 0, result.stdout + result.stderr
    units = Path(env["HOME"]) / ".config/systemd/user"
    service = (units / "dotfiles-update.service").read_text()
    timer = (units / "dotfiles-update.timer").read_text()
    assert "ExecStartPre=/bin/sleep 45" in service
    assert "WantedBy=default.target" in service
    assert "graphical-session" not in service
    assert "apply-nosecrets" in service
    assert "ExecStart=/usr/bin/env just " in service
    assert "ExecStart=/usr/bin/env atuin daemon start --force" in (units / "atuin-daemon.service").read_text()
    assert "OnCalendar=daily" in timer and "RandomizedDelaySec=30min" in timer
    assert "--user enable --now dotfiles-update.timer" in calls(env)
    assert "--user enable --now atuin-daemon.service" in calls(env)
    (Path(env["HOME"]) / "calls").unlink()
    result = run(program, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "daemon-reload" not in calls(env)
    assert "restart" not in calls(env)


def test_nonlaptop_removes_only_managed_old_graphical_target_link(stub_env, tmp_path):
    bindir, env = stub_env
    systemctl_stub(bindir)
    program, env, _ = setup_system_services(tmp_path, env, "server", "", False)
    units = Path(env["HOME"]) / ".config/systemd/user"
    link = units / "graphical-session.target.wants/dotfiles-update.service"
    link.parent.mkdir(parents=True)
    link.symlink_to("../dotfiles-update.service")
    result = run(program, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not link.is_symlink()
    link.symlink_to("/opt/custom/dotfiles-update.service")
    result = run(program, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert link.is_symlink() and link.readlink() == Path("/opt/custom/dotfiles-update.service")


def test_headless_timer_enables_linger_without_mutating_check_mode(stub_env, tmp_path):
    bindir, env = stub_env
    write_stub(bindir, "systemctl", '''echo "$*" >> "$HOME/calls"
case "$1 $2" in
  "--user is-enabled") echo enabled ;;
  "--user is-active") echo active ;;
esac
''')
    program, env, _ = setup_system_services(tmp_path, env, "server", "", False)
    write_stub(bindir, "sudo", 'test "$1" = -n && shift\nexec "$@"\n')
    write_stub(bindir, "loginctl", '''case "$1" in
  show-user) if [ -e "$STUB_STATE/linger" ]; then echo yes; else echo no; fi ;;
  enable-linger) touch "$STUB_STATE/linger" ;;
  *) exit 1 ;;
esac
''')
    check = run(program, {**env, "UNITS_CHECK": "1"})
    assert check.returncode == 0, check.stdout + check.stderr
    assert "would enable user linger" in check.stdout
    assert not (tmp_path / "linger").exists()
    applied = run(program, env)
    assert applied.returncode == 0, applied.stdout + applied.stderr
    assert (tmp_path / "linger").exists()
    second = run(program, env)
    assert second.returncode == 0, second.stdout + second.stderr
    assert "ok    ensure user linger" in second.stdout


def test_missing_template_does_not_start_stale_update_timer(stub_env, tmp_path):
    bindir, env = stub_env
    systemctl_stub(bindir)
    program, env, _ = setup_system_services(tmp_path, env, "server", "", False)
    (Path(env["DOTFILES_DIR"]) / "units/system-services").unlink()
    result = run(program, env)
    assert result.returncode != 0
    assert "enable --now dotfiles-update.timer" not in calls(env)


def test_podman_group_membership_socket_and_no_redundant_restart(stub_env, tmp_path):
    bindir, env = stub_env
    systemctl_stub(bindir)
    write_stub(bindir, "id", '''case "$1" in
-u) echo 0 ;;
-un) echo tester ;;
-nG) if [ -e "$STUB_STATE/member" ]; then echo "users podman"; else echo users; fi ;;
esac
''')
    write_stub(bindir, "getent", '[ -e "$STUB_STATE/group" ] || exit 2\n')
    write_stub(bindir, "groupadd", 'echo "groupadd $*" >> "$HOME/calls"\ntouch "$STUB_STATE/group"\n')
    write_stub(bindir, "usermod", 'echo "usermod $*" >> "$HOME/calls"\ntouch "$STUB_STATE/member"\n')
    program, env, dropin = setup_system_services(tmp_path, env, "laptop", "is_laptop: true\n", True)
    result = run(program, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (dropin / "group-access.conf").read_text() == "[Socket]\nSocketGroup=podman\nSocketMode=0660\nDirectoryMode=0710\n"
    assert "groupadd --system podman" in calls(env)
    assert "usermod -a -G podman tester" in calls(env)
    assert "restart podman.socket" in calls(env)
    assert "--user" not in calls(env)
    (Path(env["HOME"]) / "calls").unlink()
    result = run(program, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "groupadd" not in calls(env) and "usermod" not in calls(env)
    assert "restart podman.socket" not in calls(env)


def test_podman_privilege_failure_does_not_suppress_user_services(stub_env, tmp_path):
    bindir, env = stub_env
    systemctl_stub(bindir)
    write_stub(bindir, "id", '''case "$1" in
-u) echo 1000 ;;
-un) echo tester ;;
-nG) echo users ;;
esac
''')
    write_stub(bindir, "getent", "exit 2\n")
    write_stub(bindir, "sudo", "exit 1\n")
    program, env, _ = setup_system_services(tmp_path, env, "server", "", True)
    result = run(program, env)
    assert result.returncode != 0
    assert "FAIL  configure system podman socket" in result.stdout
    assert "--user enable --now dotfiles-update.timer" in calls(env)
    assert "--user enable --now atuin-daemon.service" in calls(env)


def test_retired_vps_and_skip_systemd_never_touch_services(stub_env, tmp_path):
    bindir, env = stub_env
    systemctl_stub(bindir)
    program, env, dropin = setup_system_services(tmp_path, env, "matrix", "", True)
    result = run(program, env)
    assert result.returncode == 0 and "SKIPPED" in result.stdout
    assert calls(env) == "" and not dropin.exists()
    (Path(env["DOTFILES_DIR"]) / "host_vars/server.yml").write_text("skip_systemd: true\n")
    result = run(program, {**env, "DOTFILES_MACHINE": "server"})
    assert result.returncode == 0 and "SKIPPED" in result.stdout
    assert calls(env) == "" and not dropin.exists()


def identity_setup(stub_env, tmp_path, variables):
    bindir, env = stub_env
    write_stub(bindir, "systemctl", '''echo "$*" >> "$HOME/calls"
case "$1 $2" in
  "--user is-enabled") echo enabled ;;
  "--user is-active") echo active ;;
esac
''')
    program, env, _ = setup_system_services(tmp_path, env, "server", variables, False)
    (Path(env["DOTFILES_DIR"]) / "scripts").symlink_to(REPO / "scripts")
    return program, env


@pytest.mark.parametrize("variables", ["", "identity_check: false\n", "identity_check: true\nis_laptop: true\n"])
def test_identity_check_is_not_installed_without_opt_in(stub_env, tmp_path, variables):
    program, env = identity_setup(stub_env, tmp_path, variables)
    result = run(program, env)
    assert result.returncode == 0, result.stdout + result.stderr
    home = Path(env["HOME"])
    assert not (home / ".local/bin/check-identity").exists()
    assert not (home / ".config/systemd/user/identity-check.timer").exists()
    assert "identity-check" not in calls(env)


def test_identity_check_timer_is_opt_in_idempotent_and_check_safe(stub_env, tmp_path):
    program, env = identity_setup(stub_env, tmp_path, "identity_check: true\n")
    home = Path(env["HOME"])
    script = home / ".local/bin/check-identity"
    units = home / ".config/systemd/user"
    check = run(program, {**env, "UNITS_CHECK": "1"})
    assert check.returncode == 0, check.stdout + check.stderr
    assert f"would install {script}" in check.stdout
    assert f"would install {units / 'identity-check.timer'}" in check.stdout
    assert not script.exists() and not (units / "identity-check.service").exists()
    assert "enable --now" not in calls(env)

    result = run(program, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert script.read_text() == (REPO / "scripts/check-identity.sh").read_text()
    assert script.stat().st_mode & 0o777 == 0o755
    service = (units / "identity-check.service").read_text()
    assert "Type=oneshot" in service
    assert f"ExecStart={script}" in service.replace("%h", str(home))
    assert "Environment=PATH=" in service and "/usr/bin" in service
    assert "OnFailure" not in service
    timer = (units / "identity-check.timer").read_text()
    assert "OnCalendar=*:0/15" in timer and "RandomizedDelaySec=" in timer
    assert "--user daemon-reload" in calls(env)
    assert "--user enable --now identity-check.timer" in calls(env)

    (home / "calls").unlink()
    result = run(program, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "daemon-reload" not in calls(env)


def test_only_karnataka_opts_into_the_identity_check():
    opted = [p.stem for p in (REPO / "host_vars").glob("*.yml")
             if "identity_check: true" in p.read_text()]
    assert opted == ["karnataka"]


BACKUP_UNITS = ("stalwart-backup", "stalwart-backup-check")
BACKUP_FIELDS = {
    "STALWART_BACKUP_AGE_RECIPIENT": "age1sentinelrecipient",
    "STALWART_BACKUP_UPLOAD_URL": "https://objects.example/p/sentinel-par/o/",
    "DISCORD_WEBHOOK_URL": "https://discord.example/api/webhooks/1/sentinel-hook",
}


def bw_stub(bindir, fields):
    """A vault with a `stalwart-backup` item holding these custom fields (None: no such item)
    and the private key's item. Like the CLI, `get item NAME` and `list --search NAME`
    match substrings, and `get item` fails when more than one item matches."""
    vault = [{"name": "stalwart-backup age identity", "notes": "AGE-SECRET-KEY-sentinel",
              "fields": [{"name": k, "value": "https://decoy.example/sentinel"} for k in BACKUP_FIELDS]}]
    if fields is not None:
        vault.append({"name": "stalwart-backup", "notes": None,
                      "fields": [{"name": k, "value": v} for k, v in fields.items()]})
    write_stub(bindir, "bw", f'''echo "$*" >> "$HOME/bw-calls"
case "$*" in
  "unlock --check") exit 0 ;;
  "list items --search stalwart-backup") cat <<'JSON'
{json.dumps(vault)}
JSON
  ;;
  "get item stalwart-backup") echo "More than one result was found." >&2; exit 1 ;;
  *) exit 1 ;;
esac
''')


def backup_setup(stub_env, tmp_path, variables="stalwart_backup: true\n", fields=BACKUP_FIELDS):
    bindir, env = stub_env
    bw_stub(bindir, fields)
    program, env = identity_setup(stub_env, tmp_path, variables)
    env.pop("UNITS_NO_SECRETS", None)
    return program, {**env, "BW_SESSION": "session"}


@pytest.mark.parametrize("variables", ["", "stalwart_backup: false\n", "stalwart_backup: true\nis_laptop: true\n"])
def test_stalwart_backup_is_not_installed_without_opt_in(stub_env, tmp_path, variables):
    program, env = backup_setup(stub_env, tmp_path, variables)
    result = run(program, env)
    assert result.returncode == 0, result.stdout + result.stderr
    home = Path(env["HOME"])
    assert not (home / ".local/bin/backup-stalwart.sh").exists()
    assert not list((home / ".config/systemd/user").glob("stalwart-backup*"))
    assert not (home / ".config/stalwart-backup.env").exists()
    assert not (home / "bw-calls").exists()
    assert "stalwart" not in calls(env)


@pytest.mark.parametrize("fields", [
    None,
    {k: v for k, v in BACKUP_FIELDS.items() if k != "DISCORD_WEBHOOK_URL"},
    {**BACKUP_FIELDS, "STALWART_BACKUP_AGE_RECIPIENT": "AGE-SECRET-KEY-1SENTINEL"},
    {**BACKUP_FIELDS, "STALWART_BACKUP_UPLOAD_URL": "https://x/sentinel\nEXTRA=1"},
], ids=["no-item", "missing-field", "private-key", "newline"])
def test_stalwart_backup_without_a_usable_item_writes_no_env(stub_env, tmp_path, fields):
    program, env = backup_setup(stub_env, tmp_path, fields=fields)
    home = Path(env["HOME"])
    env_file = home / ".config/stalwart-backup.env"
    result = run(program, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not env_file.exists()
    assert "left untouched" in result.stdout
    assert "sentinel" not in (result.stdout + result.stderr).lower()
    assert "--user enable --now stalwart-backup.timer" in calls(env)

    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text("existing\n")
    assert run(program, env).returncode == 0
    assert env_file.read_text() == "existing\n"


@pytest.mark.parametrize("disabled", ["no-secrets", "locked"])
def test_stalwart_backup_without_the_vault_keeps_the_env(stub_env, tmp_path, disabled):
    program, env = backup_setup(stub_env, tmp_path)
    home = Path(env["HOME"])
    env_file = home / ".config/stalwart-backup.env"
    env_file.parent.mkdir(parents=True)
    env_file.write_text("existing\n")
    if disabled == "no-secrets":
        env["UNITS_NO_SECRETS"] = "1"
    else:
        write_stub(stub_env[0], "bw", "exit 1\n")
    result = run(program, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert env_file.read_text() == "existing\n"
    assert "left untouched" in result.stdout


@pytest.mark.parametrize("fields,listing,warning", [
    (BACKUP_FIELDS, "exit 1", "lookup failed"),
    (BACKUP_FIELDS, "echo not-json", "lookup failed"),
    (None, None, "item stalwart-backup not found"),
    ({}, None, "STALWART_BACKUP_AGE_RECIPIENT missing or invalid"),
], ids=["list-fails", "garbage", "no-item", "empty-item"])
def test_stalwart_backup_env_warning_names_the_cause(stub_env, tmp_path, fields, listing, warning):
    program, env = backup_setup(stub_env, tmp_path, fields=fields)
    if listing:
        write_stub(stub_env[0], "bw", f'[ "$1" = unlock ] && exit 0\n{listing}\n')
    result = run(program, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert warning in result.stdout
    assert not (Path(env["HOME"]) / ".config/stalwart-backup.env").exists()


def test_stalwart_backup_env_from_bitwarden(stub_env, tmp_path):
    program, env = backup_setup(stub_env, tmp_path)
    home = Path(env["HOME"])
    env_file = home / ".config/stalwart-backup.env"
    check = run(program, {**env, "UNITS_CHECK": "1"})
    assert check.returncode == 0, check.stdout + check.stderr
    assert f"would write {env_file}" in check.stdout
    assert f"would install {home / '.local/bin/backup-stalwart.sh'}" in check.stdout
    assert not env_file.exists() and not (home / ".local/bin/backup-stalwart.sh").exists()
    assert not (home / "bw-calls").exists()
    assert "enable --now" not in calls(env)

    result = run(program, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert env_file.read_text() == "".join(f"{k}={v}\n" for k, v in BACKUP_FIELDS.items())
    assert env_file.stat().st_mode & 0o777 == 0o600
    assert "sentinel" not in result.stdout + result.stderr


def test_stalwart_backup_units_are_idle_without_env_and_idempotent(stub_env, tmp_path):
    program, env = backup_setup(stub_env, tmp_path, fields=None)
    home = Path(env["HOME"])
    units = home / ".config/systemd/user"
    result = run(program, env)
    assert result.returncode == 0, result.stdout + result.stderr
    script = home / ".local/bin/backup-stalwart.sh"
    assert script.read_text() == (REPO / "scripts/backup-stalwart.sh").read_text()
    assert script.stat().st_mode & 0o777 == 0o755
    for name in BACKUP_UNITS:
        service = (units / f"{name}.service").read_text()
        assert "ConditionPathExists=%h/.config/stalwart-backup.env\n" in service
        assert "EnvironmentFile=%h/.config/stalwart-backup.env\n" in service
        assert "Environment=KUBECONFIG=%h/.kube/config-karnataka-k3s\n" in service
        assert "Environment=PATH=" in service and "/usr/bin" in service and "linuxbrew/bin" in service
        assert "Type=oneshot" in service
        assert "Persistent=true" in (units / f"{name}.timer").read_text()
        assert f"--user enable --now {name}.timer" in calls(env)
    backup = (units / "stalwart-backup.service").read_text()
    assert "ExecStart=%h/.local/bin/backup-stalwart.sh\n" in backup
    assert "TimeoutStopSec=360\n" in backup and "TimeoutStartSec=8h\n" in backup
    check = (units / "stalwart-backup-check.service").read_text()
    assert "ExecStart=%h/.local/bin/backup-stalwart.sh --check\n" in check
    # Catch-up runs after a reboot start together: the check must wait for the backup.
    assert "After=stalwart-backup.service\n" in check.split("[Service]")[0]
    assert "OnCalendar=*-*-* 03:00" in (units / "stalwart-backup.timer").read_text()
    assert "OnCalendar=*-*-* 09:00" in (units / "stalwart-backup-check.timer").read_text()

    (home / "calls").unlink()
    result = run(program, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "daemon-reload" not in calls(env)


def test_only_karnataka_opts_into_the_stalwart_backup_and_gets_its_tools():
    opted = [p.stem for p in (REPO / "host_vars").glob("*.yml")
             if "stalwart_backup: true" in p.read_text()]
    assert opted == ["karnataka"]
    # karnataka is a server: the homebrew unit installs only the core lists there.
    core = yaml.safe_load((REPO / "group_vars/all.yml").read_text())["core_brews"]
    assert {"age", "jq", "kubernetes-cli"} <= set(core)
