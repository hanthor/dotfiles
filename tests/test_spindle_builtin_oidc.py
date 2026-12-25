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
from conftest import REPO, write_stub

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


def deploy(tmp_path, *args, functions=None, env=None):
    backup = tmp_path / "backup"
    if not backup.exists():
        write_state(backup)
    functions = {"age": 'cat "${@: -1}"', **(functions or {})}
    env = (env or os.environ) | {"HOME": str(tmp_path), "BACKUP_DIR": str(backup)}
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
        "caddy-etc", "compose.yaml", "livekit.secret", "livekit.yaml", "spindle.toml",
    }
    compose = yaml.safe_load((rendered / "compose.yaml").read_text())
    assert not {"mas", "postgres"} & compose["services"].keys()
    assert set(compose["secrets"]) == {"livekit_secret"}
    assert "mas" not in compose["services"]["caddy"]["depends_on"]
    assert not re.search(r"\bmas\b|postgres", (rendered / "caddy-etc/Caddyfile").read_text(), re.IGNORECASE)


@needs_yq
def test_spindle_is_its_own_issuer_without_delegated_auth(rendered):
    auth = tomllib.loads((rendered / "spindle.toml").read_text())["auth"]
    assert auth == {"builtin_oidc": True, "oidc_issuer": "https://auth.reilly.asia/"}


@needs_yq
def test_caddy_mounts_the_directory_that_holds_the_caddyfile(rendered):
    """A single-file bind mount pins the inode, so Caddy kept reading a replaced file (#513)."""
    volumes = yaml.safe_load((rendered / "compose.yaml").read_text())["services"]["caddy"]["volumes"]
    assert [v for v in volumes if "/etc/caddy" in v] == ["./caddy-etc:/etc/caddy:ro"]
    assert (rendered / "caddy-etc/Caddyfile").is_file()


# The VPS is a directory: ssh runs the command here, with /srv/spindle moved to it.
FAKE_SSH = 'cmd=${@: -1}; bash -c "${cmd//\\/srv\\/spindle/$FAKE_VPS}"\n'
FAKE_RSYNC = r'''src=${@: -2:1}; dst=${@: -1}
if [ "${dst#*:}" = /srv/spindle/ ]; then cp -r "$src." "$FAKE_VPS/"; fi
'''
FAKE_DOCKER = r'''case "$*" in
  *"cat /etc/caddy/Caddyfile") cat "${FAKE_CADDY_SEES:-$FAKE_VPS/caddy-etc/Caddyfile}" ;;
esac
'''


@pytest.fixture
def vps(tmp_path, stub_env):
    """(root, ship): a bootstrapped, already restored VPS and a full deploy to it."""
    bindir, env = stub_env
    for name, body in (("ssh", FAKE_SSH), ("rsync", FAKE_RSYNC), ("docker", FAKE_DOCKER)):
        write_stub(bindir, name, body)
    root = tmp_path / "vps"
    (root / "data").mkdir(parents=True)
    (root / "data/.restored").touch()

    def ship(**extra):
        return deploy(tmp_path, "vps.invalid", env=env | {"FAKE_VPS": str(root)} | extra)

    return root, ship


@needs_yq
@pytest.mark.parametrize("old", [None, "old live config\n"])
def test_deploy_links_the_caddyfile_and_keeps_the_old_one(vps, old):
    root, ship = vps
    if old:
        (root / "Caddyfile").write_text(old)
    for _ in range(2):  # the second run finds the link and leaves it
        result = ship()
        assert result.returncode == 0, result.stderr
    assert os.readlink(root / "Caddyfile") == "caddy-etc/Caddyfile"
    assert [p.read_text() for p in root.glob("Caddyfile.bak-*")] == ([old] if old else [])


@needs_yq
def test_deploy_backs_up_the_mounted_caddyfile(vps):
    root, ship = vps
    (root / "caddy-etc").mkdir()
    (root / "caddy-etc/Caddyfile").write_text("live routes\n")
    result = ship()
    assert result.returncode == 0, result.stderr
    assert [p.read_text() for p in root.glob("caddy-etc/Caddyfile.bak-*")] == ["live routes\n"]


@needs_yq
def test_deploy_fails_when_caddy_reads_a_stale_caddyfile(vps, tmp_path):
    _, ship = vps
    stale = tmp_path / "stale"
    stale.write_text("stale\n")
    result = ship(FAKE_CADDY_SEES=str(stale))
    assert result.returncode != 0
    assert "does not see" in result.stderr


@needs_yq
def test_caddy_sends_the_issuer_and_login_to_spindle(rendered):
    text = (rendered / "caddy-etc/Caddyfile").read_text()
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
