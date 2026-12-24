"""scripts/check-identity.sh: the synthetic check of the Stalwart identity provider.

curl is stubbed. It serves the discovery document and the health status from
the environment, and records every alert (a request with its URL on stdin).
"""
import json
import subprocess

import pytest

from conftest import REPO, write_stub

SCRIPT = REPO / "scripts" / "check-identity.sh"
ISSUER = "https://id.reilly.asia"
GOOD = {
    "issuer": ISSUER,
    "authorization_endpoint": f"{ISSUER}/login",
    "token_endpoint": f"{ISSUER}/auth/token",
    "userinfo_endpoint": f"{ISSUER}/auth/userinfo",
    "jwks_uri": f"{ISSUER}/auth/jwks.json",
}

CURL = r"""
url="${!#}"
case "$url" in
  */.well-known/openid-configuration)
    echo "$url" >> "$PROBE_LOG"
    [ "$DISCOVERY_RC" = 0 ] || exit "$DISCOVERY_RC"
    printf '%s' "$DISCOVERY" ;;
  */healthz/live) echo "$url" >> "$PROBE_LOG"; printf '%s' "$LIVE" ;;
  */healthz/ready) echo "$url" >> "$PROBE_LOG"; printf '%s' "$READY" ;;
  *) { printf '%s\n' "$@"; cat; } >> "$ALERT_LOG"; exit "$ALERT_RC" ;;
esac
"""


@pytest.fixture
def check(stub_env, tmp_path):
    """run(**env) -> (result, alerts, probed URLs)."""
    bindir, env = stub_env
    write_stub(bindir, "curl", CURL)
    write_stub(bindir, "hostname", "echo testhost\n")
    alerts, probes = tmp_path / "alerts", tmp_path / "probes"
    for name in ("NTFY_TOPIC", "NTFY_SERVER", "DISCORD_WEBHOOK_URL",
                 "IDENTITY_ISSUER", "IDENTITY_HEALTH_URL", "NOTIFY_ENV", "XDG_STATE_HOME"):
        env.pop(name, None)
    env.update(PROBE_LOG=str(probes), ALERT_LOG=str(alerts), ALERT_RC="0",
               DISCOVERY=json.dumps(GOOD), DISCOVERY_RC="0",
               LIVE="200", READY="200", NTFY_TOPIC="t0pic")

    def run(**extra):
        r = subprocess.run(["bash", str(SCRIPT)], env={**env, **extra},
                           capture_output=True, text=True, timeout=30)
        return (r, alerts.read_text() if alerts.exists() else "",
                probes.read_text().split() if probes.exists() else [])

    run.home = env["HOME"]
    return run


def test_healthy_passes_without_alert(check):
    r, alerts, probes = check(DISCORD_WEBHOOK_URL="https://discord.example/hook")
    assert r.returncode == 0, r.stderr
    assert alerts == ""
    assert probes == [f"{ISSUER}/.well-known/openid-configuration",
                      f"{ISSUER}/healthz/live", f"{ISSUER}/healthz/ready"]


@pytest.mark.parametrize("document", [
    json.dumps({**GOOD, "issuer": "https://evil.example"}),
    json.dumps({k: v for k, v in GOOD.items() if k != "jwks_uri"}),
    json.dumps({**GOOD, "token_endpoint": "http://bihar:8080/auth/token"}),
    "<html>502</html>",
    "[]",
    "",
])
def test_bad_discovery_fails_and_alerts(check, document):
    r, alerts, _ = check(DISCOVERY=document)
    assert r.returncode == 1
    assert "discovery" in r.stderr
    assert "https://ntfy.sh/t0pic" in alerts


def test_unreachable_fails_and_alerts_once(check):
    r, alerts, _ = check(DISCOVERY_RC="7", LIVE="000", READY="000")
    assert r.returncode == 1
    assert "unreachable" in r.stderr
    assert alerts.count("https://ntfy.sh/t0pic") == 1


@pytest.mark.parametrize("probe", ["LIVE", "READY"])
@pytest.mark.parametrize("status", ["503", "302"])
def test_unhealthy_probe_fails_and_alerts(check, probe, status):
    r, alerts, _ = check(**{probe: status})
    assert r.returncode == 1
    assert f"/healthz/{probe.lower()}" in alerts
    assert status in alerts


def test_health_url_can_be_changed_or_skipped(check):
    r, _, probes = check(IDENTITY_HEALTH_URL="https://tailnet.example:8445/")
    assert r.returncode == 0
    assert probes[1:] == ["https://tailnet.example:8445/healthz/live",
                          "https://tailnet.example:8445/healthz/ready"]
    r, _, probes = check(IDENTITY_HEALTH_URL="", LIVE="000", READY="000")
    assert r.returncode == 0
    assert len(probes) == 4


def test_discord_webhook_gets_json_and_is_not_in_argv_or_output(check):
    hook = "https://discord.example/api/webhooks/1/s3cret"
    r, alerts, _ = check(READY="503", NTFY_TOPIC="", DISCORD_WEBHOOK_URL=hook)
    assert r.returncode == 1
    lines = alerts.splitlines()
    assert lines[-1] == f'url = "{hook}"'  # from stdin, not an argument
    assert alerts.count(hook) == 1
    assert hook not in r.stdout + r.stderr
    payload = next(json.loads(line) for line in lines if line.startswith("{"))
    assert "testhost" in payload["content"]
    assert payload["allowed_mentions"] == {"parse": []}


def test_topic_comes_from_notify_failure_env_file(check, tmp_path):
    env_file = tmp_path / "notify.env"
    env_file.write_text("NTFY_SERVER=https://ntfy.example/\nNTFY_TOPIC=filetopic\n")
    r, alerts, _ = check(READY="503", NTFY_TOPIC="", NOTIFY_ENV=str(env_file))
    assert r.returncode == 1
    assert "https://ntfy.example/filetopic" in alerts


def test_no_alert_path_or_failed_alert_still_reports_failure(check):
    r, alerts, _ = check(READY="503", NTFY_TOPIC="")
    assert r.returncode == 1
    assert alerts == ""
    assert "no alert path" in r.stderr
    r, _, _ = check(READY="503", ALERT_RC="22")
    assert r.returncode == 1
    assert "could not send" in r.stderr


def alert_count(alerts):
    return alerts.count("https://ntfy.sh/t0pic")


def test_long_outage_repeats_the_alert_only_every_six_hours(check, stub_env, tmp_path):
    bindir, _ = stub_env
    write_stub(bindir, "date", 'echo "$NOW"\n')
    state = str(tmp_path / "state")

    def at(now, ready="503"):
        r, alerts, _ = check(NOW=str(now), READY=ready, XDG_STATE_HOME=state)
        assert r.returncode == (0 if ready == "200" else 1), r.stderr
        return alert_count(alerts)

    assert at(100000) == 1
    assert at(100900) == 1
    assert at(100000 + 21599) == 1
    assert at(100000 + 21600) == 2
    assert at(100000 + 22500) == 2
    assert at(123000, ready="200") == 2  # recovery sends nothing
    assert at(123900) == 3  # and a new failure alerts at once


@pytest.mark.parametrize("undelivered", [{"ALERT_RC": "22"}, {"NTFY_TOPIC": ""}])
def test_undelivered_alert_is_retried_by_the_next_run(check, undelivered):
    check(READY="503", **undelivered)
    _, before, _ = check(READY="200")
    check(READY="503", **undelivered)
    r, alerts, _ = check(READY="503")
    assert r.returncode == 1
    assert alert_count(alerts) == alert_count(before) + 1 + (1 if "ALERT_RC" in undelivered else 0)
