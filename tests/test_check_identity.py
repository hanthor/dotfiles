"""scripts/check-identity.sh: the synthetic check of the Stalwart identity provider.

curl is stubbed. It serves the discovery document and the health status from
the environment, and records every alert (a request with its URL on stdin).
"""
import json
import shutil
import subprocess

import pytest

from conftest import REPO, write_stub

SCRIPT = REPO / "scripts" / "check-identity.sh"
ISSUER = "https://id.reilly.asia"
LIFE_HUB = "https://life.home.reilly.asia"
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
  */api/method/ping)
    echo "$url" >> "$PROBE_LOG"
    [ "$PING_RC" = 0 ] || exit "$PING_RC"
    printf '%s' "$PING" ;;
  *) { printf '%s\n' "$@"; cat; } >> "$ALERT_LOG"; exit "$ALERT_RC" ;;
esac
"""

# `openssl s_client` prints a certificate unless NO_CERT is set. `openssl x509
# -checkend N` fails like the real one: CERT is "ok", "expiring" (valid now,
# but not N seconds from now), "expired" or "unparseable" (x509 cannot read it).
OPENSSL = r"""
case "$1" in
  s_client)
    echo "$*" >> "$CERT_LOG"
    [ -z "$NO_CERT" ] || exit 1
    printf 'CONNECTED\n-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n' ;;
  x509)
    cat >/dev/null
    [ "$CERT" != unparseable ] || exit 1
    [ "$2" = -noout ] || exit 2
    [ -n "$3" ] || exit 0  # only parsing
    [ "$3" = -checkend ] || exit 2
    case "$CERT:$4" in
      ok:*|expiring:0) exit 0 ;;
      *) exit 1 ;;
    esac ;;
esac
"""


@pytest.fixture
def check(stub_env, tmp_path):
    """run(**env) -> (result, alerts, probed URLs)."""
    bindir, env = stub_env
    write_stub(bindir, "curl", CURL)
    write_stub(bindir, "openssl", OPENSSL)
    write_stub(bindir, "hostname", "echo testhost\n")
    alerts, probes = tmp_path / "alerts", tmp_path / "probes"
    certs = tmp_path / "certs"
    for name in ("NTFY_TOPIC", "NTFY_SERVER", "DISCORD_WEBHOOK_URL",
                 "IDENTITY_ISSUER", "IDENTITY_HEALTH_URL", "LIFE_HUB_URL",
                 "IDENTITY_CERT_WARN_DAYS", "NO_CERT", "NOTIFY_ENV", "XDG_STATE_HOME"):
        env.pop(name, None)
    env.update(PROBE_LOG=str(probes), ALERT_LOG=str(alerts), ALERT_RC="0",
               DISCOVERY=json.dumps(GOOD), DISCOVERY_RC="0",
               LIVE="200", READY="200", NTFY_TOPIC="t0pic", CERT_LOG=str(certs),
               PING=json.dumps({"message": "pong"}), PING_RC="0", CERT="ok")

    def run(**extra):
        r = subprocess.run(["bash", str(SCRIPT)], env={**env, **extra},
                           capture_output=True, text=True, timeout=30)
        return (r, alerts.read_text() if alerts.exists() else "",
                probes.read_text().split() if probes.exists() else [])

    run.certs = lambda: certs.read_text().splitlines() if certs.exists() else []
    run.home = env["HOME"]
    run.bindir = bindir
    return run


def test_healthy_passes_without_alert(check):
    r, alerts, probes = check(DISCORD_WEBHOOK_URL="https://discord.example/hook")
    assert r.returncode == 0, r.stderr
    assert alerts == ""
    assert probes == [f"{ISSUER}/.well-known/openid-configuration",
                      f"{ISSUER}/healthz/live", f"{ISSUER}/healthz/ready",
                      f"{LIFE_HUB}/api/method/ping"]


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
    assert probes[1:3] == ["https://tailnet.example:8445/healthz/live",
                           "https://tailnet.example:8445/healthz/ready"]
    r, _, probes = check(IDENTITY_HEALTH_URL="", LIVE="000", READY="000")
    assert r.returncode == 0
    assert probes[4:] == [f"{ISSUER}/.well-known/openid-configuration",
                          f"{LIFE_HUB}/api/method/ping"]  # no health probes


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


def test_life_hub_url_can_be_changed_or_skipped(check):
    r, _, probes = check(LIFE_HUB_URL="https://hub.example:8443/")
    assert r.returncode == 0, r.stderr
    assert probes[-1] == "https://hub.example:8443/api/method/ping"
    assert "-connect hub.example:8443" in " ".join(check.certs())
    r, _, probes = check(LIFE_HUB_URL="", PING_RC="7")
    assert r.returncode == 0, r.stderr
    assert not any("/api/method/ping" in p for p in probes[4:])
    assert len(check.certs()) == 3  # two before, then the issuer only


@pytest.mark.parametrize("env", [
    {"PING_RC": "7"},
    {"PING": "<html>502</html>"},
    {"PING": json.dumps({"message": "nope"})},
    {"PING": ""},
])
def test_bad_life_hub_fails_and_alerts(check, env):
    r, alerts, _ = check(**env)
    assert r.returncode == 1
    assert "life hub" in r.stderr
    assert f"{LIFE_HUB}/api/method/ping" in alerts
    assert alert_count(alerts) == 1


@pytest.mark.parametrize("state, text", [
    ("expiring", "expires within 14 days"),
    ("expired", "has expired"),
])
def test_expiring_certificate_fails_and_alerts(check, state, text):
    r, alerts, _ = check(CERT=state)
    assert r.returncode == 1
    # Both the issuer and the life hub certificates are checked.
    assert r.stderr.count(text) == 2
    assert "id.reilly.asia:443" in alerts
    assert "life.home.reilly.asia:443" in alerts
    assert alert_count(alerts) == 1


def test_certificate_warning_period_is_set_by_days(check):
    r, alerts, _ = check(CERT="expiring", IDENTITY_CERT_WARN_DAYS="30")
    assert r.returncode == 1
    assert "expires within 30 days" in alerts


def test_valid_certificate_is_checked_with_sni(check):
    r, alerts, _ = check()
    assert r.returncode == 0, r.stderr
    assert alerts == ""
    assert check.certs() == [
        "s_client -connect id.reilly.asia:443 -servername id.reilly.asia",
        "s_client -connect life.home.reilly.asia:443 -servername life.home.reilly.asia"]


def test_unreachable_host_does_not_also_warn_about_its_certificate(check):
    r, alerts, _ = check(NO_CERT="1", CERT="expired", DISCOVERY_RC="7", PING_RC="7")
    assert r.returncode == 1
    assert "unreachable" in r.stderr
    assert "certificate" not in r.stderr + alerts


@pytest.mark.parametrize("days", ["0", ""])
def test_cert_warn_days_zero_or_empty_skips_the_check(check, days):
    r, alerts, _ = check(CERT="expired", IDENTITY_CERT_WARN_DAYS=days)
    assert r.returncode == 0, r.stderr
    assert alerts == ""
    assert check.certs() == []


def test_non_https_url_is_not_checked_for_a_certificate(check):
    r, _, _ = check(LIFE_HUB_URL="http://bihar:8080", CERT="expired")
    assert r.returncode == 1  # the issuer certificate only
    assert len(check.certs()) == 1


@pytest.fixture
def path_without_openssl(check, tmp_path):
    """A PATH with the curl stub and the tools the script needs, but no openssl."""
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("bash", "sed", "timeout", "cat", "head", "date", "rm", "mkdir", "jq", "uname"):
        (tools / name).symlink_to(shutil.which(name))
    for name in ("curl", "hostname"):
        (tools / name).symlink_to(check.bindir / name)
    return str(tools)


def test_missing_openssl_is_reported_once(check, path_without_openssl):
    r, alerts, _ = check(PATH=path_without_openssl)
    assert r.returncode == 1
    assert r.stderr.count("openssl not found") == 1
    assert "openssl not found" in alerts
    assert alert_count(alerts) == 1
    r, _, _ = check(PATH=path_without_openssl, IDENTITY_CERT_WARN_DAYS="0")
    assert r.returncode == 0, r.stderr  # no certificate check, so no openssl needed


@pytest.mark.parametrize("days", ["08", "014", "0014"])
def test_leading_zero_warn_days_are_decimal_not_octal(check, days):
    r, alerts, _ = check(CERT="expiring", IDENTITY_CERT_WARN_DAYS=days)
    assert r.returncode == 1
    assert "value too great" not in r.stderr
    assert r.stderr.count(f"expires within {int(days)} days") == 2
    assert alert_count(alerts) == 1


@pytest.mark.parametrize("days", ["00", "000"])
def test_zeros_skip_the_certificate_check(check, days):
    r, _, _ = check(CERT="expired", IDENTITY_CERT_WARN_DAYS=days)
    assert r.returncode == 0, r.stderr
    assert check.certs() == []


@pytest.mark.parametrize("days", ["7d", "-1", "1.5", "abc", " 7", "99999999999999999999"])
def test_invalid_warn_days_is_an_alert_and_the_rest_still_runs(check, days):
    r, alerts, probes = check(IDENTITY_CERT_WARN_DAYS=days, READY="503")
    assert r.returncode == 1
    assert "IDENTITY_CERT_WARN_DAYS" in r.stderr
    assert "IDENTITY_CERT_WARN_DAYS" in alerts
    assert "/healthz/ready" in alerts  # the other checks are not skipped
    assert check.certs() == []
    assert alert_count(alerts) == 1


def test_invalid_warn_days_alone_fails_the_run(check):
    r, alerts, _ = check(IDENTITY_CERT_WARN_DAYS="7d")
    assert r.returncode == 1
    assert "7d" in alerts


@pytest.mark.parametrize("url, connect, servername", [
    ("https://[::1]:8443/", "[::1]:8443", None),
    ("https://[::1]", "[::1]:443", None),
    ("https://user:pw@hub.example:8443/x", "hub.example:8443", "hub.example"),
    ("https://hub.example?x=1:2", "hub.example:443", "hub.example"),
    ("https://hub.example#frag", "hub.example:443", "hub.example"),
    ("https://hub.example:", "hub.example:443", "hub.example"),
    ("https://hub.example:/x", "hub.example:443", "hub.example"),
    ("https://[::1]:", "[::1]:443", None),
    ("https://10.0.0.1:8443", "10.0.0.1:8443", None),
    ("https://10.0.0.1", "10.0.0.1:443", None),
    ("https://10.0.0.1:/x", "10.0.0.1:443", None),
    ("https://1.example:8443", "1.example:8443", "1.example"),
])
def test_certificate_host_and_port_come_from_the_url(check, url, connect, servername):
    r, _, _ = check(LIFE_HUB_URL=url)
    assert r.returncode == 0, r.stderr
    line = check.certs()[-1]
    assert line.startswith(f"s_client -connect {connect}")
    assert ("-servername" in line) == (servername is not None)
    if servername:
        assert line.endswith(f"-servername {servername}")
    assert "pw" not in line


@pytest.mark.parametrize("days", ["", "1", "30"])
def test_unreadable_certificate_is_reported_not_called_expired(check, days):
    r, alerts, _ = check(CERT="unparseable", **({"IDENTITY_CERT_WARN_DAYS": days} if days else {}))
    assert r.returncode == 1
    assert r.stderr.count("could not read the certificate of") == 2
    assert "id.reilly.asia:443" in alerts
    assert "expired" not in r.stderr + alerts
    assert "expires within" not in r.stderr + alerts
    assert alert_count(alerts) == 1


@pytest.mark.parametrize("env", [
    {"LIFE_HUB_URL": "https://user:pw@hub.example:8443/", "PING_RC": "7"},
    {"LIFE_HUB_URL": "https://user:pw@hub.example:8443/", "PING": "<html>"},
    {"LIFE_HUB_URL": "https://user:pw@hub.example/a?x=y@z", "PING_RC": "7"},
    {"IDENTITY_ISSUER": "https://user:pw@id.example"},
    {"IDENTITY_ISSUER": "https://user:pw@id.example", "DISCOVERY_RC": "7"},
    {"IDENTITY_ISSUER": "https://user:pw@id.example", "READY": "503"},
    {"IDENTITY_HEALTH_URL": "https://user:pw@tailnet.example:8445/", "READY": "503"},
    {"LIFE_HUB_URL": "https://user:pw@hub.example", "CERT": "expired"},
    {"LIFE_HUB_URL": "https://user:pw@hub.example", "CERT": "unparseable"},
])
def test_password_in_a_url_is_not_in_the_output_or_the_alert(check, env):
    r, alerts, _ = check(**env)
    assert r.returncode == 1
    assert alerts
    for text in (r.stdout, r.stderr, alerts):
        assert "pw" not in text
        assert "user:" not in text
    if "READY" in env:  # the URL is still named, without its userinfo
        assert "/healthz/ready" in alerts


def test_failure_text_keeps_the_path_and_query_of_the_url(check):
    r, alerts, _ = check(LIFE_HUB_URL="https://user:pw@hub.example:8443/a?x=y@z", PING_RC="7")
    assert "life hub unreachable: https://hub.example:8443/a?x=y@z/api/method/ping" in alerts
