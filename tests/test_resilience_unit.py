"""units/resilience.sh: notify-failure / disk check+guard / DNS / swapfile wiring.

The unit writes to literal system paths (/etc, /usr/local, /swapfile); like
test_server_units_check, the tests run a copy with those paths rewritten
into a fake root, stub systemctl/sudo/swap tools, and assert deployment,
check-mode non-mutation, idempotency, opt-ins/opt-outs, secret handling
(the ntfy topic must never reach stdout), and grow-only swap sizing.
"""
import os
import stat
import subprocess
from pathlib import Path

import pytest

from conftest import REPO, write_stub

PUNJAB_LIKE = """\
disk_guard_enabled: true
disk_guard_roots:
  - "~/dev"
  - "~/tuna-wt"
dns_resilience_enabled: true
swapfile_enabled: true
swapfile_size_gb: 1
"""


@pytest.fixture
def resilience(stub_env, tmp_path):
    bindir, env = stub_env
    root = tmp_path / "system"
    (root / "etc").mkdir(parents=True)
    (root / "etc/fstab").write_text("/dev/root / ext4 defaults 0 1\n")
    repo = tmp_path / "repo"
    (repo / "host_vars").mkdir(parents=True)
    (repo / "units").mkdir()
    for name in ("lib.sh", "laptop-services", "system-services"):
        (repo / "units" / name).symlink_to(REPO / "units" / name)
    text = (REPO / "units/resilience.sh").read_text()
    for path in ("/etc", "/usr/local", "/swapfile"):
        text = text.replace(path, str(root / path.lstrip("/")))
    program = repo / "units/resilience.sh"
    program.write_text(text)
    calls = tmp_path / "calls"
    env.update(DOTFILES_DIR=str(repo), DOTFILES_MACHINE="testhost",
               CALLS=str(calls), UNITS_NO_SECRETS="1", BREW_PREFIX="/nonexistent")
    write_stub(bindir, "sudo", '[ "$1" = -n ] && shift\nexec "$@"\n')
    write_stub(bindir, "systemctl", '''echo "systemctl $*" >> "$CALLS"
[ "$1" != --user ] || shift
case "$1" in
  is-enabled) echo "${ENABLED_STATE:-enabled}"; [ "${ENABLED_STATE:-enabled}" = enabled ] || exit 1 ;;
  is-active) echo "${ACTIVE_STATE:-active}"; [ "${ACTIVE_STATE:-active}" = active ] || exit 3 ;;
esac
''')
    # Swap tools: dd truncates to seek+count MiB instead of writing zeros;
    # swapon/swapoff track active state in $SWAP_STATE.
    write_stub(bindir, "dd", '''echo "dd $*" >> "$CALLS"
python3 - "$@" <<'PY'
import os, sys
args = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
size = (int(args.get("seek", 0)) + int(args["count"])) * 1048576
with open(args["of"], "r+b") as f:
    f.truncate(size)
PY
''')
    write_stub(bindir, "mkswap", 'echo "mkswap $*" >> "$CALLS"\n')
    # chown root:root cannot succeed as the non-root CI user via the sudo stub.
    write_stub(bindir, "chown", 'echo "chown $*" >> "$CALLS"\n')
    write_stub(bindir, "swapon", '''echo "swapon $*" >> "$CALLS"
case "$*" in
  *--show=USED*) echo "${SWAP_USED:-0}" ;;
  *--show=NAME*) [ -f "$SWAP_STATE" ] && cat "$SWAP_STATE" ;;
  *) echo "$1" > "$SWAP_STATE" ;;
esac
''')
    write_stub(bindir, "swapoff", 'echo "swapoff $*" >> "$CALLS"\nrm -f "$SWAP_STATE"\n')
    write_stub(bindir, "blkid", 'echo swap\n')
    env["SWAP_STATE"] = str(tmp_path / "swap-state")

    def run(host_vars="", **extra):
        (repo / "host_vars/testhost.yml").write_text(host_vars)
        return subprocess.run(["bash", str(program)], env={**env, **extra},
                              capture_output=True, text=True, timeout=60)

    return run, root, Path(env["HOME"]), calls, bindir, env


def snapshot(*roots):
    result = {}
    for base in roots:
        for path in sorted(base.rglob("*")):
            if path.is_symlink():
                value = ("link", os.readlink(path))
            elif path.is_file():
                value = ("file", path.read_bytes())
            else:
                value = ("dir",)
            result[str(path)] = (path.lstat().st_mode, value)
    return result


def test_defaults_deploy_notify_and_disk_check_only(resilience):
    run, root, home, calls, _, _ = resilience
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    units = home / ".config/systemd/user"
    assert (home / ".local/bin/notify-failure").exists()
    assert "ExecStart=%h/.local/bin/notify-failure %i" in \
        (units / "notify-failure@.service").read_text()
    check = (units / "disk-usage-check.service").read_text()
    assert "OnFailure=notify-failure@%n.service" in check
    assert "disk-usage-check.py 90 / /var /home" in check
    assert not (units / "disk-guard.timer").exists()
    assert not (root / "etc/systemd/resolved.conf.d").exists()
    assert not (root / "swapfile").exists()
    # No secret available: env file neither created nor required.
    assert not (home / ".config/notify-failure.env").exists()
    log = calls.read_text()
    assert "systemctl --user enable --now disk-usage-check.timer" in log
    assert "disk-guard" not in log

    calls.unlink()
    again = run()
    assert again.returncode == 0, again.stdout + again.stderr
    assert "daemon-reload" not in calls.read_text()  # second apply: no changes


def test_opt_ins_deploy_disk_guard_dns_and_swap(resilience):
    run, root, home, calls, _, _ = resilience
    stale = root / "usr/local/sbin/dns-watchdog.sh"
    stale.parent.mkdir(parents=True)
    stale.write_text("hand-installed\n")
    r = run(PUNJAB_LIKE)
    assert r.returncode == 0, r.stdout + r.stderr
    units = home / ".config/systemd/user"
    guard = (units / "disk-guard.service").read_text()
    assert "--roots ~/dev ~/tuna-wt" in guard
    assert "--tier1 80 --tier2 88 --tier3 94" in guard
    assert "OnCalendar=*:0/10" in (units / "disk-guard.timer").read_text()
    assert (home / ".local/bin/disk-guard.py").exists()

    fallback = root / "etc/systemd/resolved.conf.d/90-fallback-dns.conf"
    assert fallback.read_text() == "[Resolve]\nFallbackDNS=1.1.1.1 8.8.8.8 9.9.9.9\n"
    oom = root / "etc/systemd/system/systemd-resolved.service.d/oom-protect.conf"
    assert oom.read_text() == "[Service]\nOOMScoreAdjust=-900\n"
    watchdog = (root / "etc/systemd/system/dns-watchdog.service").read_text()
    assert "--max-failures 2" in watchdog
    assert "api.anthropic.com github.com" in watchdog
    assert f"--notify-env {home}/.config/notify-failure.env" in watchdog
    assert (root / "usr/local/bin/dns-watchdog").exists()
    assert not stale.exists()  # superseded hand-installed script removed
    log = calls.read_text()
    assert "systemctl restart systemd-resolved" in log
    assert "systemctl enable --now dns-watchdog.timer" in log
    assert "systemctl --user enable --now disk-guard.timer" in log

    swap = root / "swapfile"
    assert swap.stat().st_size == 1024 * 1048576
    assert (root / "etc/fstab").read_text().count("/swapfile none swap sw 0 0") == 1

    calls.unlink()
    again = run(PUNJAB_LIKE)
    assert again.returncode == 0, again.stdout + again.stderr
    assert (root / "etc/fstab").read_text().count("/swapfile none swap sw 0 0") == 1
    log = calls.read_text()
    assert "daemon-reload" not in log and "restart systemd-resolved" not in log
    assert "dd " not in log and "mkswap" not in log


def test_check_mode_reports_without_mutating(resilience):
    run, root, home, calls, _, _ = resilience
    before = snapshot(root, home)
    r = run(PUNJAB_LIKE, UNITS_CHECK="1", ENABLED_STATE="disabled",
            ACTIVE_STATE="inactive")
    assert r.returncode == 0, r.stdout + r.stderr
    for expected in ("would install", "notify-failure@.service",
                     "disk-guard.timer", "90-fallback-dns.conf",
                     "would create 1 GiB", "would enable disk-guard.timer",
                     "would enable dns-watchdog.timer",
                     "would restart systemd-resolved"):
        assert expected in r.stdout, expected
    assert snapshot(root, home) == before
    for call in calls.read_text().splitlines():
        words = call.split()
        if words[0] == "swapon":
            assert words[1].startswith("--show"), call  # read-only inspection
            continue
        assert words[1] in ("--user", "is-enabled", "is-active"), call
        assert "enable --now" not in call and "daemon-reload" not in call

    applied = run(PUNJAB_LIKE)
    assert applied.returncode == 0, applied.stdout + applied.stderr
    clean = run(PUNJAB_LIKE, UNITS_CHECK="1")
    assert clean.returncode == 0, clean.stdout + clean.stderr
    assert "would " not in clean.stdout


def test_notify_env_from_bitwarden_never_prints_topic(resilience):
    run, root, home, calls, bindir, env = resilience
    write_stub(bindir, "bw", '''case "$1 $2" in
  "unlock --check") exit 0 ;;
  "get password") echo "sentinel-topic-value" ;;
  *) exit 1 ;;
esac
''')
    r = run("", UNITS_NO_SECRETS="0", BW_SESSION="session")
    assert r.returncode == 0, r.stdout + r.stderr
    env_file = home / ".config/notify-failure.env"
    assert env_file.read_text() == \
        "NTFY_SERVER=https://ntfy.sh\nNTFY_TOPIC=sentinel-topic-value\n"
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    assert "sentinel-topic-value" not in r.stdout + r.stderr

    # Item disappears / vault locks: existing env file is left untouched.
    write_stub(bindir, "bw", "exit 1\n")
    r = run("", UNITS_NO_SECRETS="0", BW_SESSION="session")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "sentinel-topic-value" in env_file.read_text()
    r = run("")  # --no-secrets path
    assert r.returncode == 0
    assert "sentinel-topic-value" in env_file.read_text()


def test_swap_grow_only_and_drain_guard(resilience):
    run, root, home, calls, _, env = resilience
    swap = root / "swapfile"
    with open(swap, "wb") as f:
        f.truncate(2048 * 1048576)  # already bigger than the 1 GiB desired
    r = run("swapfile_enabled: true\nswapfile_size_gb: 1\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert swap.stat().st_size == 2048 * 1048576  # never shrinks
    assert "dd " not in calls.read_text()

    # Grow 512 MiB -> 1 GiB while active with little swap in use.
    with open(swap, "wb") as f:
        f.truncate(512 * 1048576)
    Path(env["SWAP_STATE"]).write_text(f"{swap}\n")
    calls.unlink()
    r = run("swapfile_enabled: true\nswapfile_size_gb: 1\n", SWAP_USED="0")
    assert r.returncode == 0, r.stdout + r.stderr
    assert swap.stat().st_size == 1024 * 1048576
    log = calls.read_text()
    assert log.index("swapoff") < log.index("mkswap") < log.rindex("swapon")

    # Grow refused (PARTIAL, no swapoff) when swap in use is huge.
    with open(swap, "wb") as f:
        f.truncate(512 * 1048576)
    Path(env["SWAP_STATE"]).write_text(f"{swap}\n")
    calls.unlink()
    r = run("swapfile_enabled: true\nswapfile_size_gb: 1\n",
            SWAP_USED=str(10**15))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "PARTIAL" in r.stdout
    assert "swapoff" not in calls.read_text()
    assert swap.stat().st_size == 512 * 1048576


def test_disk_guard_opt_out_removes_units(resilience):
    run, root, home, calls, _, _ = resilience
    assert run(PUNJAB_LIKE).returncode == 0
    units = home / ".config/systemd/user"
    assert (units / "disk-guard.timer").exists()
    r = run("")  # disk_guard_enabled back to default false
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (units / "disk-guard.timer").exists()
    assert not (units / "disk-guard.service").exists()
    assert "disable --now disk-guard.timer" in calls.read_text()


def test_dns_watchdog_posts_ntfy_on_restart_without_logging_topic(stub_env, tmp_path):
    bindir, env = stub_env
    write_stub(bindir, "getent", "exit 1\n")
    write_stub(bindir, "systemctl", 'echo "$@" >> "$CALLS"\n')
    write_stub(bindir, "logger", 'echo "$@" >> "$LOGGER_LOG"\n')
    write_stub(bindir, "curl", 'printf "%s\\n" "$@" > "$CURL_LOG"\n')
    write_stub(bindir, "hostname", "echo testhost\n")
    env.update(CALLS=str(tmp_path / "calls"), LOGGER_LOG=str(tmp_path / "logger"),
               CURL_LOG=str(tmp_path / "curl"))
    notify_env = tmp_path / "notify-failure.env"
    notify_env.write_text("NTFY_SERVER=https://ntfy.example\nNTFY_TOPIC=sentinel-topic\n")
    script = REPO / "units/laptop-services/dns-watchdog.sh"
    args = ["bash", str(script), "--state-file", str(tmp_path / "failures"),
            "--notify-env", str(notify_env), "api.anthropic.com", "github.com"]
    first = subprocess.run(args, env=env, capture_output=True, text=True)
    assert first.returncode == 0
    assert not (tmp_path / "curl").exists()  # one failure: no restart, no post
    second = subprocess.run(args, env=env, capture_output=True, text=True)
    assert second.returncode == 0
    assert "restart systemd-resolved" in (tmp_path / "calls").read_text()
    curl_args = (tmp_path / "curl").read_text()
    assert curl_args.splitlines()[-1] == "https://ntfy.example/sentinel-topic"
    assert "sentinel-topic" not in second.stdout + second.stderr
    assert "sentinel-topic" not in (tmp_path / "logger").read_text()
