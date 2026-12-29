"""The Spindle VPS kit signs users in with Spindle's built-in OIDC, without MAS or Postgres.

The encrypted cluster-state is replaced by a plain tar of made-up secrets, and
`age`, `ssh` and `rsync` by exported bash functions. yq is the real one, because
the LiveKit config is rendered with it.
"""
import base64
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tomllib

import pytest
import yaml
from conftest import REPO

KIT = REPO / "docs/src/servers/spindle-vps"


def have_mikefarah_yq():
    if not shutil.which("yq"):
        return False
    return "mikefarah" in subprocess.run(["yq", "--version"], capture_output=True, text=True).stdout


needs_yq = pytest.mark.skipif(not have_mikefarah_yq(), reason="needs Mike Farah yq")


def write_state(backup):
    """Cluster-state with only the LiveKit secret: no MAS secrets, dump or store archive."""
    value = base64.b64encode(b"livekit-test").decode()
    secrets = {"items": [{
        "metadata": {"namespace": "ess", "name": "ess-generated"},
        "data": {"ELEMENT_CALL_LIVEKIT_SECRET": value},
    }]}
    backup.mkdir()
    with tarfile.open(backup / "cluster-state.himachal.tar.gz.age", "w:gz") as tar:
        body = json.dumps(secrets).encode()
        info = tarfile.TarInfo("./resources/secrets.yaml")
        info.size = len(body)
        tar.addfile(info, io.BytesIO(body))


def deploy(tmp_path, *args, functions=None):
    backup = tmp_path / "backup"
    if not backup.exists():
        write_state(backup)
    functions = {"age": 'cat "${@: -1}"', **(functions or {})}
    env = os.environ | {"HOME": str(tmp_path), "BACKUP_DIR": str(backup)}
    env |= {f"BASH_FUNC_{name}%%": f"() {{ {body}; }}" for name, body in functions.items()}
    return subprocess.run(
        ["bash", str(KIT / "deploy.sh"), *map(str, args)], env=env, capture_output=True, text=True, timeout=60
    )


def full_deploy(tmp_path, restored):
    """A full deploy against a fake host. Returns the result and the remote calls in order."""
    log = tmp_path / "calls"
    marker = 0 if restored else 1
    functions = {
        "ssh": f'local c="${{@: -1}}"; printf "ssh %s\\n" "${{c//$\'\\n\'/ }}" >> "{log}"; '
               f'case "$c" in *.restored*) return {marker};; "uname -m") echo aarch64;; esac',
        "rsync": f'echo "rsync ${{@: -1}}" >> "{log}"',
    }
    result = deploy(tmp_path, "vps.invalid", functions=functions)
    return result, log.read_text().splitlines()


@pytest.fixture
def rendered(tmp_path):
    out = tmp_path / "out"
    result = deploy(tmp_path, "--render-only", out)
    assert result.returncode == 0, result.stderr
    return out


@needs_yq
def test_render_has_no_mas_or_postgres(rendered):
    assert {p.name for p in rendered.iterdir()} == {
        "Caddyfile", "compose.yaml", "livekit.secret", "livekit.yaml", "spindle.toml",
    }
    compose = yaml.safe_load((rendered / "compose.yaml").read_text())
    assert not {"mas", "postgres"} & compose["services"].keys()
    assert set(compose["secrets"]) == {"livekit_secret"}
    assert "mas" not in compose["services"]["caddy"]["depends_on"]
    assert not re.search(r"\bmas\b|postgres", (rendered / "Caddyfile").read_text(), re.IGNORECASE)


@needs_yq
def test_spindle_is_its_own_issuer_without_delegated_auth(rendered):
    auth = tomllib.loads((rendered / "spindle.toml").read_text())["auth"]
    assert auth == {"builtin_oidc": True, "oidc_issuer": "https://auth.reilly.asia/"}


@needs_yq
def test_caddy_sends_the_issuer_and_login_to_spindle(rendered):
    text = (rendered / "Caddyfile").read_text()
    assert "auth.reilly.asia {\n\treverse_proxy spindle:8008\n}" in text
    assert "handle /_matrix/* {\n\t\treverse_proxy spindle:8008\n\t}" in text


def test_deploy_checks_the_restored_marker_before_the_rsync():
    source = (KIT / "deploy.sh").read_text()
    assert source.index("data/.restored") < source.index("rsync -a")
    assert "--remove-orphans" not in source


@needs_yq
def test_deploy_stops_on_a_host_without_the_restored_marker(tmp_path):
    result, calls = full_deploy(tmp_path, restored=False)
    assert result.returncode == 1
    assert "README" in result.stderr
    assert ".restored" in calls[-1], calls
    assert not any(c.startswith("rsync") for c in calls)


@needs_yq
def test_deploy_backs_up_the_live_config_before_shipping(tmp_path):
    result, calls = full_deploy(tmp_path, restored=True)
    assert result.returncode == 0, result.stderr
    ship = [i for i, c in enumerate(calls) if c.startswith("rsync")]
    assert len(ship) == 1
    backup = [i for i, c in enumerate(calls) if ".bak-" in c]
    assert backup and backup[0] < ship[0]
    for name in ("compose.yaml", "Caddyfile", "spindle.toml"):
        assert name in calls[backup[0]]
