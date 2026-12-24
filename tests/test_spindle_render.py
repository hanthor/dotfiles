"""deploy.sh --render-only: the default output, and the opt-in Stalwart sign-in.

age, yq and bw are stubs; the encrypted state is a plain tar of made-up secrets.
"""
import base64
import io
import json
import shutil
import subprocess
import sys
import tarfile
import tomllib

import pytest
from conftest import REPO, write_stub

KIT = "docs/src/servers/spindle-vps"
BREW = 'export PATH="/home/linuxbrew/.linuxbrew/bin:$PATH"\n'
ITEM = "spindle-stalwart-oidc"
CLIENT_SECRET = 'stalwart-"client"-secret'
MAS_SECRET = "mas-shared-secret"

# The few yq calls deploy.sh makes: YAML to JSON, a two-file merge, and a parse check.
YQ = f"""exec {sys.executable} - "$@" <<'PY'
import json, sys, yaml
def merge(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        return a | {{k: merge(a[k], v) if k in a else v for k, v in b.items()}}
    return b
args = sys.argv[1:]
if args[0] == "eval-all":
    a, b = (yaml.safe_load(open(f)) for f in args[-2:])
    print(yaml.safe_dump(merge(a, b)))
else:
    print(json.dumps(yaml.safe_load(open(args[-1]))))
PY
"""


def secret(name, **data):
    return {"metadata": {"namespace": "ess", "name": name},
            "data": {k: base64.b64encode(v.encode()).decode() for k, v in data.items()}}


@pytest.fixture
def deploy(stub_env, tmp_path):
    """Run a copy of the kit whose PATH line cannot put real tools before the stubs."""
    bindir, env = stub_env
    repo = tmp_path / "repo"
    shutil.copytree(REPO / KIT, repo / KIT)
    (repo / "scripts").mkdir()
    shutil.copy(REPO / "scripts/bw-unlock.sh", repo / "scripts")
    script = repo / KIT / "deploy.sh"
    text = script.read_text()
    assert BREW in text
    script.write_text(text.replace(BREW, ""))

    write_stub(bindir, "age", 'cat "${@: -1}"\n')
    write_stub(bindir, "yq", YQ)
    write_stub(bindir, "bw", f'''echo "$*" >> "$HOME/bw.log"
[ "$BW_SESSION" = test-session ] && [ "$*" = "get password {ITEM}" ] || exit 1
printf '%s\\n' "$TEST_CLIENT_SECRET"
''')

    backup = tmp_path / "backup"
    resources = {
        "secrets": [
            secret("ess-generated", MAS_SYNAPSE_SHARED_SECRET=MAS_SECRET, MAS_ENCRYPTION_SECRET="e",
                   MAS_RSA_PRIVATE_KEY="r", MAS_ECDSA_PRIME256V1_PRIVATE_KEY="p",
                   ELEMENT_CALL_LIVEKIT_SECRET="l"),
            secret("ess-matrix-authentication-service", POSTGRES_PASSWORD="pg"),
        ],
        "configmaps": [{
            "metadata": {"namespace": "ess", "name": "ess-matrix-authentication-service"},
            "data": {"mas-config-underrides.yaml": "a: 1\n", "mas-config-overrides.yaml": "b: 2\n"},
        }],
    }
    for name in ("s3/postgres/shutdown-export-2026-10-25/ess_ess-spindle-data.tar.gz",
                 "s3/postgres/2026-10-25/mas.dump"):
        (backup / name).parent.mkdir(parents=True)
        (backup / name).touch()
    with tarfile.open(backup / "cluster-state.himachal.tar.gz.age", "w:gz") as tar:
        for name, items in resources.items():
            body = json.dumps({"items": items}).encode()
            info = tarfile.TarInfo(f"./resources/{name}.yaml")
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))

    env.update(BACKUP_DIR=str(backup), BW_SESSION="test-session", TEST_CLIENT_SECRET=CLIENT_SECRET)

    def run(*args, **extra):
        return subprocess.run(["bash", str(script), *map(str, args)], env={**env, **extra},
                              capture_output=True, text=True)

    run.bw_log = tmp_path / "home/bw.log"
    return run


def test_default_render_keeps_delegated_auth_and_needs_no_bitwarden(deploy, tmp_path):
    out = tmp_path / "out"
    result = deploy("--render-only", out)
    assert result.returncode == 0, result.stderr
    assert (out / "spindle.toml").read_text() == (REPO / KIT / "spindle.base.toml").read_text() + (
        "\n[auth.delegated]\n"
        'issuer = "https://auth.reilly.asia/"\n'
        'introspection_endpoint = "http://mas:8080/oauth2/introspect"\n'
        f'homeserver_secret = "{MAS_SECRET}"\n'
    )
    assert {str(p.relative_to(out)) for p in out.rglob("*") if p.is_file()} == {
        "Caddyfile", "compose.yaml", "livekit.secret", "livekit.yaml", "spindle.toml", "mas/config.yaml",
        "mas/secrets/MAS_ECDSA_PRIME256V1_PRIVATE_KEY", "mas/secrets/MAS_ENCRYPTION_SECRET",
        "mas/secrets/MAS_RSA_PRIVATE_KEY", "mas/secrets/MAS_SYNAPSE_SHARED_SECRET",
        "mas/secrets/POSTGRES_PASSWORD",
    }
    assert not deploy.bw_log.exists()


def test_stalwart_render_signs_in_through_stalwart(deploy, tmp_path):
    out = tmp_path / "out"
    result = deploy("--render-only", out, "--stalwart")
    assert result.returncode == 0, result.stderr
    text = (out / "spindle.toml").read_text()
    config = tomllib.loads(text)
    # Spindle refuses an upstream provider beside [auth.delegated].
    assert config["auth"] == {
        "builtin_oidc": True,
        "oidc_issuer": "https://auth.reilly.asia/",
        "upstream_oidc": [{
            "id": "stalwart",
            "name": "reilly.asia SSO",
            "issuer": "https://id.reilly.asia",
            "client_id": "spindle",
            "client_secret_file": "/etc/spindle/stalwart-client.secret",
            "token_endpoint_auth_method": "client_secret_post",
            "scopes": ["openid", "profile", "email"],
            "localpart_claim": "name",
            "displayname_claim": "name",
            "fetch_userinfo": True,
            "link_existing_by_email": False,
        }],
    }
    base = tomllib.loads((REPO / KIT / "spindle.base.toml").read_text())
    assert {k: v for k, v in config.items() if k != "auth"} == {k: v for k, v in base.items() if k != "auth"}

    secret_file = out / "stalwart-client.secret"
    assert secret_file.read_text().rstrip("\n") == CLIENT_SECRET
    assert secret_file.stat().st_mode & 0o777 == 0o600
    for leak in (CLIENT_SECRET, MAS_SECRET):
        assert leak not in text + result.stdout + result.stderr


@pytest.mark.parametrize("extra", [{"BW_SESSION": "wrong"}, {"TEST_CLIENT_SECRET": ""}])
def test_stalwart_render_fails_without_the_client_secret(deploy, tmp_path, extra):
    result = deploy("--render-only", tmp_path / "out", "--stalwart", **extra)
    assert result.returncode != 0
    assert ITEM in result.stderr
    assert not (tmp_path / "out/spindle.toml").exists()


@pytest.mark.parametrize("args", [("vps", "--stalwart"), ("--stalwart", "vps"), ("vps", "ubuntu", "--stalwart"),
                                  ("--render-only", "out", "--stalwrt")])
def test_stalwart_is_render_only(deploy, tmp_path, args):
    result = deploy(*[tmp_path / a if a == "out" else a for a in args])
    assert result.returncode == 2
    assert "--stalwart" in result.stderr
    assert not (tmp_path / "out").exists()
