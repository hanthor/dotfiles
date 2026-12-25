"""Invariants for home-k3s/karnataka/konflux-prod (prepared, not applied).

These lock the safety properties the manifests claim: no secrets in git,
the tunnel fronts only the PaC controller, dex is gated to the
projectbluefin maintainers team with demo removal as a separate step,
and the janitor ships in dry-run deleting succeeded pods only.
"""

import re

import yaml

from conftest import REPO

DIR = REPO / "home-k3s" / "karnataka" / "konflux-prod"


def load(name):
    return [d for d in yaml.safe_load_all((DIR / name).read_text()) if d]


def test_all_yaml_parses():
    for path in sorted(DIR.glob("*.yaml")):
        assert load(path.name), path.name


def test_no_secret_objects_or_credential_literals():
    for path in sorted(DIR.glob("*.yaml")):
        text = path.read_text()
        assert "kind: Secret" not in text, path.name
        # bcrypt hashes, tunnel tokens and OAuth secrets must never land here.
        assert not re.search(r"\$2[aby]\$\d\d\$", text), path.name
        assert "eyJ" not in text, path.name


def test_tunnel_routes_only_to_pac_controller():
    docs = load("cloudflared.yaml")
    config = next(d for d in docs if d["kind"] == "ConfigMap")
    ingress = yaml.safe_load(config["data"]["config.yaml"])["ingress"]
    assert ingress[0]["hostname"] == "konflux.reilly.asia"
    assert ingress[0]["service"] == (
        "http://pipelines-as-code-controller.pipelines-as-code"
        ".svc.cluster.local:8080"
    )
    assert ingress[-1] == {"service": "http_status:404"}
    # Placeholder UUID: applying as-is must fail closed, not run a tunnel
    # someone else's credentials could claim.
    assert "REPLACE_WITH_TUNNEL_UUID" in config["data"]["config.yaml"]
    deploy = next(d for d in docs if d["kind"] == "Deployment")
    volumes = deploy["spec"]["template"]["spec"]["volumes"]
    secret_vols = [v["secret"]["secretName"] for v in volumes if "secret" in v]
    assert secret_vols == ["cloudflared-tunnel-credentials"]


def test_dex_github_gated_to_maintainers_team():
    patch = yaml.safe_load((DIR / "dex-github-maintainers.patch.yaml").read_text())
    dex = patch["spec"]["ui"]["spec"]["dex"]
    connector = dex["config"]["connectors"][0]
    assert connector["type"] == "github"
    assert connector["config"]["orgs"] == [
        {"name": "projectbluefin", "teams": ["maintainers"]}
    ]
    # Credentials by secret reference only.
    assert connector["config"]["clientID"] == "$GITHUB_CLIENT_ID"
    assert connector["config"]["clientSecret"] == "$GITHUB_CLIENT_SECRET"
    env = {e["name"]: e["valueFrom"]["secretKeyRef"] for e in dex["dex"]["env"]}
    assert env["GITHUB_CLIENT_ID"] == {"name": "github-client", "key": "clientID"}
    assert env["GITHUB_CLIENT_SECRET"] == {
        "name": "github-client",
        "key": "clientSecret",
    }
    # Phase 1 must not remove the demo users (lockout safety).
    assert "staticPasswords" not in dex["config"]


def test_dex_demo_removal_is_separate_patch():
    patch = yaml.safe_load((DIR / "dex-remove-demo.patch.yaml").read_text())
    config = patch["spec"]["ui"]["spec"]["dex"]["config"]
    assert config == {
        "enablePasswordDB": False,
        "passwordConnector": None,
        "staticPasswords": None,
    }


def test_quotas_bound_tenant():
    docs = load("quotas.yaml")
    quota = next(d for d in docs if d["kind"] == "ResourceQuota")
    assert quota["metadata"]["namespace"] == "default-tenant"
    hard = quota["spec"]["hard"]
    assert hard["pods"] == "40"
    assert hard["requests.cpu"] == "16"
    assert hard["requests.memory"] == "64Gi"
    limit = next(d for d in docs if d["kind"] == "LimitRange")
    container = limit["spec"]["limits"][0]
    # Default limit must not admission-reject heavy-class requests.
    assert container["default"]["memory"] == container["max"]["memory"] == "64Gi"


def test_janitor_dry_run_succeeded_only():
    docs = load("janitor.yaml")
    cron = next(d for d in docs if d["kind"] == "CronJob")
    container = cron["spec"]["jobTemplate"]["spec"]["template"]["spec"][
        "containers"
    ][0]
    env = {e["name"]: e["value"] for e in container["env"]}
    assert env["DRY_RUN"] == "true"
    assert env["NAMESPACE"] == "default-tenant"
    script = container["args"][0]
    assert "status.phase=Succeeded" in script
    assert "status.phase=Failed" not in script
    role = next(d for d in docs if d["kind"] == "Role")
    assert role["rules"] == [
        {"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list", "delete"]}
    ]
