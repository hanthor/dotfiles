"""Tests for hives/canary/*.sh, the school stacked-PR canary tooling.

The scripts hard-code /var/srv/hives-host, /var/srv/hives and /run/hive-upgrade.lock
and drive podman, rsync, systemd-run and the compose wrapper. Each test copies them
into tmp_path with those three paths rewritten, and shadows every external command
with a stub on PATH, so nothing touches the host. The stubs record their calls in
`calls.log`; podman's behaviour is steered by files in the `knobs` directory.
"""
import os
import re
import subprocess

import pytest

from conftest import REPO, write_stub

CANARY = REPO / "hives/canary"
SCRIPTS = ["canary-env.sh", "canary-deploy.sh", "canary-rollback.sh",
           "canary-update.sh", "canary-watch.sh"]

STOCK_BIN = "hive-6.108.0-amd64"
STOCK_DASH = "dashboard-6.108.0.html"
FORK_BIN = "hive-6.108.0-stacked-da1f0fd38-amd64"
FORK_DASH = "dashboard-6.108.0-stacked-da1f0fd38.html"
NEW_BIN = "hive-6.108.0-stacked-abc1234ff-amd64"
NEW_DASH = "dashboard-6.108.0-stacked-abc1234ff.html"

COMPOSE = """\
services:
  school:
    volumes:
      - {h}/bin/{bin}:/usr/local/bin/hive
      - {h}/bin/{dash}:/srv/dashboard.html
  reef:
    volumes:
      - {h}/bin/{bin}:/usr/local/bin/hive
      - {h}/bin/{dash}:/srv/dashboard.html
"""

PODMAN = r"""
echo "podman $*" >> "{calls}"
k="{knobs}"
case "$1" in
  inspect) cat "$k/inspect" 2>/dev/null || echo "true 0" ;;
  logs) cat "$k/logs" 2>/dev/null ;;
  ps) echo "hives-school-1=Up" ;;
  stop) ;;
  exec)
    case "$*" in
      *"hive --version"*) cat "$k/version" 2>/dev/null || echo "hive 6.108.0 da1f0fd" ;;
      *"/api/status"*) cat "$k/status" 2>/dev/null || echo '{{"agents":[{{}},{{}},{{}}]}}' ;;
      *"api-key"*) [ -e "$k/no-pi" ] && exit 1; exit 0 ;;
    esac ;;
esac
exit 0
"""

# Advances the clock 30 s per `date +%s` so the watch loop ends without sleeping.
DATE = r"""
if [ "$1" = "+%s" ]; then
  f="{knobs}/clock"; t=$(cat "$f" 2>/dev/null || echo 1000000); t=$((t+30)); echo "$t" > "$f"; echo "$t"
else exec /usr/bin/date "$@"; fi
"""


@pytest.fixture
def canary(stub_env, tmp_path):
    bindir, env = stub_env
    host = tmp_path / "host"
    hives = tmp_path / "hives"
    knobs = tmp_path / "knobs"
    calls = tmp_path / "calls.log"
    lock = tmp_path / "upgrade.lock"
    c = host / "canary"
    for d in (host / "bin", c, hives / "school", knobs):
        d.mkdir(parents=True)
    calls.write_text("")
    for name in SCRIPTS:
        text = (CANARY / name).read_text()
        text = (text.replace("/var/srv/hives-host", str(host))
                    .replace("/var/srv/hives", str(hives))
                    .replace("/run/hive-upgrade.lock", str(lock)))
        (c / name).write_text(text)
        (c / name).chmod(0o755)
    (hives / ".env").write_text('HIVE_DASHBOARD_TOKEN="tok"\n')
    (hives / "school" / "data.txt").write_text("school state")

    compose = host / "compose.testhost.yaml"
    compose.write_text(COMPOSE.format(h=host, bin=STOCK_BIN, dash=STOCK_DASH))
    (host / "hive-upgrade").write_text("stock upgrade")
    # `hives` is the compose wrapper: `config` validates, `up` recreates.
    write_stub(host, "hives", f"""
echo "hives $*" >> "{calls}"
[ "$1" = config ] && [ -e "{knobs}/bad-config" ] && exit 1
[ "$1" = up ] && [ -e "{knobs}/up-fails" ] && exit 1
exit 0
""")

    for f in (FORK_BIN, FORK_DASH, NEW_BIN, NEW_DASH, "hive-upgrade"):
        (c / f).write_text(f"staged {f}")
    write_stub(bindir, "podman", PODMAN.format(calls=calls, knobs=knobs))
    write_stub(bindir, "date", DATE.format(knobs=knobs))
    for name in ("rsync", "systemd-run", "systemctl", "logger", "chcon", "sleep", "curl"):
        write_stub(bindir, name, f'echo "{name} $*" >> "{calls}"\n'
                   + ('[ -e "' + str(knobs) + '/health-code" ] && { cat "' + str(knobs)
                      + '/health-code"; exit 0; }; printf 200\n' if name == "curl" else ""))
    write_stub(bindir, "hostname", "echo testhost")

    class C:
        pass

    o = C()
    o.__dict__.update(host=host, hives=hives, knobs=knobs, calls=calls, lock=lock, c=c,
                      compose=compose, state=c / "state", env=env, bindir=bindir)
    o.pin = host / "pin" / "school"
    o.run = lambda script, *args, **kw: subprocess.run(
        ["bash", str(c / script), *args], env={**env, **kw.get("env", {})},
        capture_output=True, text=True, timeout=60)
    o.log = lambda: calls.read_text()
    o.knob = lambda name, text="": (knobs / name).write_text(text)
    return o


def school_block(text):
    return text.split("  reef:")[0]


def reef_block(text):
    return text.split("  reef:")[1]


# --- canary-deploy.sh --------------------------------------------------------

def test_deploy_swaps_only_school_to_the_fork_build(canary):
    r = canary.run("canary-deploy.sh")
    assert r.returncode == 0, r.stdout + r.stderr
    text = canary.compose.read_text()
    assert FORK_BIN in school_block(text) and FORK_DASH in school_block(text)
    assert STOCK_BIN not in school_block(text)
    # reef must stay on the stock build
    assert STOCK_BIN in reef_block(text) and FORK_BIN not in reef_block(text)
    # fork build installed beside the stock one, pin written, watch started
    assert (canary.host / "bin" / FORK_BIN).read_text() == f"staged {FORK_BIN}"
    assert "stacked-PR canary" in canary.pin.read_text()
    assert (canary.host / "hive-upgrade").read_text() == "staged hive-upgrade"
    log = canary.log()
    assert "hives up -d school" in log
    assert "systemd-run --unit=hive-canary-watch" in log and "canary-watch.sh" in log


def test_deploy_takes_backups_before_changing_anything(canary):
    canary.run("canary-deploy.sh")
    st = canary.state
    assert STOCK_BIN in (st / "compose.pre-canary.yaml").read_text()
    assert (st / "hive-upgrade.pre-canary").read_text() == "stock upgrade"
    assert (st / "agents-before").read_text().strip() == "3"
    assert (st / "deployed-at").read_text().strip().endswith("Z")
    assert oct(st.stat().st_mode & 0o777) == "0o700"
    assert "rsync -a --delete" in canary.log()


def test_deploy_refuses_while_maintenance_file_exists(canary):
    (canary.host / "maintenance").write_text("")
    r = canary.run("canary-deploy.sh")
    assert r.returncode == 1 and "maintenance file present" in r.stdout
    assert STOCK_BIN in canary.compose.read_text() and not canary.pin.exists()


def test_deploy_refuses_when_school_container_is_not_running_here(canary):
    canary.knob("inspect", "false 0")
    r = canary.run("canary-deploy.sh")
    assert r.returncode == 1 and "not running here" in r.stdout
    assert not canary.pin.exists()


def test_deploy_refuses_while_hive_upgrade_holds_the_lock(canary):
    holder = subprocess.Popen(["flock", str(canary.lock), "sleep", "30"])
    try:
        for _ in range(100):  # wait until the holder owns the lock
            if canary.lock.exists():
                break
            subprocess.run(["sleep", "0.05"])
        r = canary.run("canary-deploy.sh")
    finally:
        holder.kill()
        holder.wait()
    assert r.returncode == 1 and "hive-upgrade is running" in r.stdout
    assert not canary.pin.exists()


def test_deploy_refuses_when_school_is_not_on_the_stock_binary(canary):
    canary.compose.write_text(COMPOSE.format(h=canary.host, bin=FORK_BIN, dash=FORK_DASH))
    r = canary.run("canary-deploy.sh")
    assert r.returncode == 1 and f"school is not on {STOCK_BIN}" in r.stdout
    assert not canary.pin.exists()


@pytest.mark.parametrize("missing", [FORK_BIN, FORK_DASH])
def test_deploy_refuses_when_a_fork_file_is_not_staged(canary, missing):
    (canary.c / missing).unlink()
    r = canary.run("canary-deploy.sh")
    assert r.returncode == 1 and f"missing staged {canary.c}/{missing}" in r.stdout
    assert STOCK_BIN in canary.compose.read_text()


def test_deploy_restores_compose_and_pin_when_the_new_compose_is_invalid(canary):
    canary.knob("bad-config")
    before = canary.compose.read_text()
    r = canary.run("canary-deploy.sh")
    assert r.returncode == 1 and "does not validate" in r.stdout
    assert canary.compose.read_text() == before
    assert not canary.pin.exists()
    assert "hives up" not in canary.log()


def test_deploy_hands_off_to_rollback_when_compose_up_fails(canary):
    canary.knob("up-fails")
    # rollback runs for real here: it restores school's stock mounts
    r = canary.run("canary-deploy.sh")
    assert r.returncode == 1
    assert "ROLLBACK school canary: compose up failed" in r.stdout
    text = canary.compose.read_text()
    assert STOCK_BIN in school_block(text) and FORK_BIN not in text
    assert not canary.pin.exists()


# --- canary-rollback.sh ------------------------------------------------------

def deployed(canary):
    assert canary.run("canary-deploy.sh").returncode == 0
    canary.calls.write_text("")


def test_rollback_restores_stock_mounts_and_removes_the_pin(canary):
    deployed(canary)
    r = canary.run("canary-rollback.sh", "bad vibes")
    assert r.returncode == 0, r.stdout + r.stderr
    text = canary.compose.read_text()
    assert STOCK_BIN in school_block(text) and STOCK_DASH in school_block(text)
    assert FORK_BIN not in text and FORK_DASH not in text
    assert not canary.pin.exists()
    assert "ROLLBACK school canary: bad vibes" in r.stdout
    log = canary.log()
    assert "systemctl stop hive-canary-watch.service" in log
    assert "hives up -d school" in log
    assert "rsync" not in log, "data is only restored on request"


def test_rollback_defaults_the_reason_to_manual(canary):
    deployed(canary)
    r = canary.run("canary-rollback.sh")
    assert "ROLLBACK school canary: manual" in r.stdout


def test_rollback_restore_data_stops_the_container_and_copies_the_backup_back(canary):
    deployed(canary)
    r = canary.run("canary-rollback.sh", "--restore-data", "disk full")
    assert r.returncode == 0
    assert "ROLLBACK school canary: disk full" in r.stdout
    log = canary.log()
    assert "podman stop hives-school-1" in log
    assert f"rsync -a --delete {canary.state}/school-data/ {canary.hives}/school/" in log
    assert log.index("podman stop") < log.index("rsync") < log.index("hives up")


def test_rollback_from_the_watch_does_not_stop_the_watch_unit(canary):
    deployed(canary)
    canary.run("canary-rollback.sh", env={"CANARY_FROM_WATCH": "1"})
    assert "systemctl stop" not in canary.log()


def test_rollback_without_a_pre_canary_backup_leaves_compose_alone(canary):
    canary.compose.write_text(COMPOSE.format(h=canary.host, bin=FORK_BIN, dash=FORK_DASH))
    r = canary.run("canary-rollback.sh")
    assert r.returncode == 1 and "no pre-canary compose backup" in r.stdout
    assert FORK_BIN in canary.compose.read_text()


def test_rollback_keeps_unrelated_compose_edits_made_during_the_canary(canary):
    deployed(canary)
    canary.compose.write_text(canary.compose.read_text() + "  extra:\n    image: other\n")
    canary.run("canary-rollback.sh")
    text = canary.compose.read_text()
    assert "extra:\n    image: other" in text and FORK_BIN not in text


def test_rollback_restores_the_whole_compose_if_recreating_school_fails(canary):
    deployed(canary)
    canary.compose.write_text(canary.compose.read_text() + "  junk: broken\n")
    canary.knob("up-fails")
    r = canary.run("canary-rollback.sh")
    assert "compose up failed; restoring the whole pre-canary compose" in r.stdout
    assert "junk" not in canary.compose.read_text()
    assert canary.log().count("hives up") == 2


# --- canary-update.sh --------------------------------------------------------

def test_update_requires_both_names(canary):
    r = canary.run("canary-update.sh", NEW_BIN)
    assert r.returncode != 0 and "dash" in r.stderr


def test_update_refuses_when_the_new_build_is_not_staged(canary):
    deployed(canary)
    (canary.c / NEW_DASH).unlink()
    r = canary.run("canary-update.sh", NEW_BIN, NEW_DASH)
    assert r.returncode == 1 and f"missing staged {canary.c}/{NEW_DASH}" in r.stdout


def test_update_refuses_when_school_is_not_pinned_to_the_canary(canary):
    r = canary.run("canary-update.sh", NEW_BIN, NEW_DASH)
    assert r.returncode == 1 and "not pinned to the canary" in r.stdout
    assert STOCK_BIN in canary.compose.read_text()


def test_update_repoints_school_and_the_env_file(canary):
    deployed(canary)
    r = canary.run("canary-update.sh", NEW_BIN, NEW_DASH)
    assert r.returncode == 0, r.stdout + r.stderr
    text = canary.compose.read_text()
    assert NEW_BIN in school_block(text) and NEW_DASH in school_block(text)
    assert FORK_BIN not in text
    env = (canary.c / "canary-env.sh").read_text()
    assert f"FORK_BIN={NEW_BIN}\n" in env and f"FORK_DASH={NEW_DASH}\n" in env
    assert (canary.host / "bin" / NEW_BIN).exists()
    assert list(canary.state.glob("compose.pre-update-*.yaml"))
    log = canary.log()
    assert "systemctl stop hive-canary-watch.service" in log
    assert "hives up -d school" in log and "systemd-run" in log


def test_update_hands_off_to_rollback_when_compose_up_fails(canary):
    deployed(canary)
    canary.knob("up-fails")
    r = canary.run("canary-update.sh", NEW_BIN, NEW_DASH)
    assert r.returncode == 1
    assert "ROLLBACK school canary: compose up failed on update" in r.stdout
    assert FORK_BIN not in canary.compose.read_text() and not canary.pin.exists()


def test_update_stops_on_an_invalid_compose_and_keeps_env_unchanged(canary):
    deployed(canary)
    canary.knob("bad-config")
    r = canary.run("canary-update.sh", NEW_BIN, NEW_DASH)
    assert r.returncode == 1 and "does not validate" in r.stdout
    assert f"FORK_BIN={FORK_BIN}\n" in (canary.c / "canary-env.sh").read_text()


def test_update_leaves_the_watch_script_untouched(canary):
    deployed(canary)
    before = (canary.c / "canary-watch.sh").read_text()
    canary.run("canary-update.sh", NEW_BIN, NEW_DASH)
    assert (canary.c / "canary-watch.sh").read_text() == before


# --- canary-watch.sh ---------------------------------------------------------

GOOD_LOGS = ('{"level":"INFO","msg":"governor eval complete"}\n'
             "[contribute-ws] task assigned\n")


def watch(canary, minutes="5", logs=GOOD_LOGS):
    canary.state.mkdir(exist_ok=True)
    (canary.state / "deployed-at").write_text("2026-01-01T00:00:00Z\n")
    (canary.state / "agents-before").write_text("3\n")
    (canary.state / "errors-before-60m").write_text("0\n")
    if logs is not None:
        canary.knob("logs", logs)
    return canary.run("canary-watch.sh", env={"WATCH_MIN": minutes})


def test_watch_keeps_the_canary_when_every_check_passes(canary):
    r = watch(canary)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "canary healthy" in r.stdout
    assert "rollback" not in canary.log().lower()


@pytest.mark.parametrize("knob,content,reason", [
    ("inspect", "true 2", "not up cleanly"),
    ("inspect", "false 0", "not up cleanly"),
    ("version", "hive 6.108.0 0000000", "not running the canary binary"),
    ("health-code", "503", "/api/health returned 503"),
    ("status", '{"agents":[{}]}', "reports 1 agents (was 3)"),
    ("status", '{"agents":[]}', "reports 0 agents"),
    ("no-pi", "", "pi/Kiro wiring lost"),
])
def test_watch_rolls_back_on_a_failed_health_check(canary, knob, content, reason):
    canary.knob(knob, content)
    r = watch(canary)
    assert "health check failed: " in r.stdout and reason in r.stdout
    line = next(l for l in r.stdout.splitlines() if "ROLLBACK school canary" in l)
    assert "health watch: " in line and reason in line
    assert "systemctl stop" not in canary.log(), "the watch must not stop itself mid-rollback"


def test_watch_rolls_back_on_a_panic_line(canary):
    r = watch(canary, logs=GOOD_LOGS + "panic: nil pointer\n")
    assert "1 panic/fatal lines" in r.stdout and "ROLLBACK" in r.stdout


def test_watch_rolls_back_on_an_error_spike(canary):
    errors = '{"level":"ERROR"}\n' * 21
    r = watch(canary, logs=GOOD_LOGS + errors)
    assert "21 ERROR lines since deploy (was 0" in r.stdout


def test_watch_tolerates_errors_up_to_the_baseline_threshold(canary):
    (canary.state).mkdir(exist_ok=True)
    errors = '{"level":"ERROR"}\n' * 20
    r = watch(canary, logs=GOOD_LOGS + errors)
    assert r.returncode == 0 and "canary healthy" in r.stdout


def test_watch_requires_a_completed_governor_eval(canary):
    r = watch(canary, logs="[contribute-ws] task assigned\n")
    assert "no governor eval completed in 5 min" in r.stdout and "ROLLBACK" in r.stdout


def test_watch_requires_relay_task_activity(canary):
    r = watch(canary, logs='{"level":"INFO","msg":"governor eval complete"}\n')
    assert "no relay task activity in 5 min" in r.stdout and "ROLLBACK" in r.stdout


def test_watch_requires_at_least_five_passes(canary):
    r = watch(canary, minutes="1")
    assert "only 1 health passes" in r.stdout or "only 2 health passes" in r.stdout
    assert "ROLLBACK" in r.stdout


def test_watch_after_an_update_expects_the_new_build_sha(canary):
    """#486: the watch reads the sha from canary-env.sh, so an update retargets it."""
    deployed(canary)
    assert canary.run("canary-update.sh", NEW_BIN, NEW_DASH).returncode == 0
    canary.knob("version", "hive 6.108.0 abc1234")
    r = watch(canary)
    assert r.returncode == 0 and "canary healthy" in r.stdout, r.stdout
    canary.knob("version", "hive 6.108.0 da1f0fd")
    r = watch(canary)
    assert "school is not running the canary binary" in r.stdout and "ROLLBACK" in r.stdout


def test_watch_rolls_back_when_it_cannot_read_a_sha_from_fork_bin(canary):
    env = canary.c / "canary-env.sh"
    env.write_text(re.sub(r"^FORK_BIN=.*$", "FORK_BIN=hive-custom-amd64", env.read_text(), flags=re.M))
    r = watch(canary)
    assert "cannot read the build sha from FORK_BIN=hive-custom-amd64" in r.stdout
    assert "ROLLBACK" in r.stdout
