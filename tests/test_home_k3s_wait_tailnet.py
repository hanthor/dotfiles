import subprocess

import pytest

from conftest import REPO, write_stub

# Each host pins the Tailscale address its K3s API binds to; k3s.service runs
# the script as ExecStartPre, so a wrong pass lets K3s start on a missing IP
# and a wrong fail keeps the node down.
SCRIPTS = {
    "default": ("home-k3s/wait-tailnet.sh", "100.66.158.127"),
    "bihar": ("home-k3s/bihar/wait-tailnet.sh", "100.103.44.48"),
    "karnataka": ("home-k3s/karnataka/wait-tailnet.sh", "100.66.158.127"),
}
MESSAGE = "K3s cannot start: expected Tailscale address is not present\n"


@pytest.fixture
def run(tmp_path, stub_env):
    """run(script, ip_output, appear_after=None) -> (CompletedProcess, ip calls, sleeps)."""
    bindir, env = stub_env
    log = tmp_path / "ip.log"
    sleeps = tmp_path / "sleep.log"
    count = tmp_path / "count"
    # `ip` prints $IP_OUT; once $APPEAR_AFTER calls have been made it prints
    # $IP_LATE instead, to model tailscaled assigning the address late.
    write_stub(bindir, "ip", r'''
echo "$*" >> "$IP_LOG"
n=$(( $(cat "$IP_COUNT" 2>/dev/null || echo 0) + 1 ))
echo "$n" > "$IP_COUNT"
if [ -n "${APPEAR_AFTER:-}" ] && [ "$n" -gt "$APPEAR_AFTER" ]; then
  printf '%s\n' "$IP_LATE"
else
  printf '%s\n' "${IP_OUT:-}"
fi
''')
    write_stub(bindir, "sleep", 'echo "$1" >> "$SLEEP_LOG"\n')
    env.update(IP_LOG=str(log), IP_COUNT=str(count), SLEEP_LOG=str(sleeps))

    def go(script, ip_out="", appear_after=None, ip_late=""):
        e = dict(env, IP_OUT=ip_out, IP_LATE=ip_late)
        if appear_after is not None:
            e["APPEAR_AFTER"] = str(appear_after)
        r = subprocess.run(["sh", str(REPO / script)], env=e, capture_output=True, text=True)
        calls = log.read_text().splitlines() if log.exists() else []
        slept = sleeps.read_text().splitlines() if sleeps.exists() else []
        return r, calls, slept

    return go


def line(addr):
    return f"4: tailscale0    inet {addr}/32 scope global tailscale0\\       valid_lft forever"


@pytest.mark.parametrize("name", SCRIPTS)
def test_returns_immediately_when_address_present(run, name):
    script, addr = SCRIPTS[name]
    r, calls, slept = run(script, line(addr))
    assert r.returncode == 0
    assert r.stderr == ""
    assert calls == ["-4 -o addr show dev tailscale0"]
    assert slept == []


@pytest.mark.parametrize("name", SCRIPTS)
def test_waits_until_address_appears(run, name):
    script, addr = SCRIPTS[name]
    r, calls, slept = run(script, "", appear_after=3, ip_late=line(addr))
    assert r.returncode == 0
    assert len(calls) == 4
    assert slept == ["1"] * 3


@pytest.mark.parametrize("name", SCRIPTS)
def test_fails_after_sixty_attempts_when_address_never_appears(run, name):
    script, _ = SCRIPTS[name]
    r, calls, slept = run(script, "")
    assert r.returncode == 1
    assert r.stderr == MESSAGE
    assert r.stdout == ""
    assert len(calls) == 60
    assert slept == ["1"] * 60


def test_bihar_does_not_accept_the_default_host_address(run):
    r, _, _ = run(SCRIPTS["bihar"][0], line(SCRIPTS["default"][1]))
    assert r.returncode == 1
    assert r.stderr == MESSAGE


def test_default_does_not_accept_the_bihar_address(run):
    r, _, _ = run(SCRIPTS["default"][0], line(SCRIPTS["bihar"][1]))
    assert r.returncode == 1


@pytest.mark.parametrize("addr", ["100.66.158.12", "100.66.158.1270", "100x66x158x127"])
def test_near_miss_address_is_not_a_match(run, addr):
    # The pattern is a fixed string ending in "/32 ", so a prefix of the
    # expected address (or a regex-style wildcard match) must not pass.
    r, _, _ = run(SCRIPTS["default"][0], line(addr))
    assert r.returncode == 1


def test_other_prefix_length_is_not_a_match(run):
    r, _, _ = run(SCRIPTS["default"][0], "4: tailscale0    inet 100.66.158.127/24 scope global tailscale0")
    assert r.returncode == 1
