"""deploy.sh --render-only DIR --builtin-oidc renders the Spindle kit without MAS.

The encrypted cluster-state is replaced by a plain tar of made-up secrets, and
`age` by an exported bash function that prints it. yq is the real one, because
the render is mostly yq expressions.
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
BACKUP_FILES = (
    "s3/postgres/shutdown-export-2026-10-25/ess_ess-spindle-data.tar.gz",
    "s3/postgres/2026-10-25/mas.dump",
)
MAS_KEYS = (
    "MAS_SYNAPSE_SHARED_SECRET",
    "MAS_ENCRYPTION_SECRET",
    "MAS_RSA_PRIVATE_KEY",
    "MAS_ECDSA_PRIME256V1_PRIVATE_KEY",
)


def have_mikefarah_yq():
    if not shutil.which("yq"):
        return False
    return "mikefarah" in subprocess.run(["yq", "--version"], capture_output=True, text=True).stdout


needs_yq = pytest.mark.skipif(not have_mikefarah_yq(), reason="needs Mike Farah yq")


def item(name, data):
    return {"metadata": {"namespace": "ess", "name": name}, "data": data}


def write_state(backup, mas):
    """Cluster-state with the LiveKit secret, and the MAS ones only if `mas`."""
    generated = {"ELEMENT_CALL_LIVEKIT_SECRET": "livekit-test"}
    secrets, configmaps = [], []
    if mas:
        generated |= {k: f"{k}-test" for k in MAS_KEYS}
        secrets.append(item("ess-matrix-authentication-service", {"POSTGRES_PASSWORD": "pg-test"}))
        configmaps.append(item("ess-matrix-authentication-service", {
            "mas-config-underrides.yaml": "http: {}\n",
            "mas-config-overrides.yaml": 'database:\n  host: "postgres.postgres.svc.cluster.local"\n',
        }))
    secrets.append(item("ess-generated", generated))
    for secret in secrets:
        secret["data"] = {k: base64.b64encode(v.encode()).decode() for k, v in secret["data"].items()}
    backup.mkdir()
    with tarfile.open(backup / "cluster-state.himachal.tar.gz.age", "w:gz") as tar:
        for name, items in (("secrets", secrets), ("configmaps", configmaps)):
            body = json.dumps({"items": items}).encode()
            info = tarfile.TarInfo(f"./resources/{name}.yaml")
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    if mas:
        for name in BACKUP_FILES:
            (backup / name).parent.mkdir(parents=True, exist_ok=True)
            (backup / name).touch()


def deploy(tmp_path, *args, mas=False, env=None):
    backup = tmp_path / "backup"
    if not backup.exists():
        write_state(backup, mas)
    env = (env or os.environ) | {
        "HOME": str(tmp_path),
        "BACKUP_DIR": str(backup),
        "BASH_FUNC_age%%": '() { cat "${@: -1}"; }',
    }
    return subprocess.run(
        ["bash", str(KIT / "deploy.sh"), *map(str, args)], env=env, capture_output=True, text=True, timeout=60
    )


@pytest.fixture
def rendered(tmp_path):
    out = tmp_path / "out"
    result = deploy(tmp_path, "--render-only", out, "--builtin-oidc")
    assert result.returncode == 0, result.stderr
    return out


@needs_yq
def test_spindle_is_its_own_issuer_on_the_old_mas_host(rendered):
    base = tomllib.loads((KIT / "spindle.base.toml").read_text())
    config = tomllib.loads((rendered / "spindle.toml").read_text())
    assert config.pop("auth") == {"builtin_oidc": True, "oidc_issuer": "https://auth.reilly.asia/"}
    base.pop("auth")
    assert config == base


@needs_yq
def test_compose_drops_only_mas_and_postgres(rendered):
    want = yaml.safe_load((KIT / "compose.yaml").read_text())
    del want["services"]["mas"], want["services"]["postgres"], want["secrets"]["pg_superuser"]
    want["services"]["caddy"]["depends_on"].remove("mas")
    assert yaml.safe_load((rendered / "compose.yaml").read_text()) == want


@needs_yq
def test_caddy_sends_login_and_the_issuer_to_spindle(rendered):
    text = (rendered / "caddy-etc/Caddyfile").read_text()
    assert not re.search(r"\bmas\b", text, re.IGNORECASE)
    assert "auth.reilly.asia {\n\treverse_proxy spindle:8008\n}" in text
    # Every other line of the kit's Caddyfile is still there, in order.
    kit = (KIT / "Caddyfile").read_text()
    start = kit.index("\t# Login, logout and refresh belong to MAS")
    end = kit.index("\thandle /_matrix/*")
    assert text == (kit[:start] + kit[end:]).replace("mas:8080", "spindle:8008")


@needs_yq
def test_no_mas_files_are_rendered(rendered):
    assert {p.name for p in rendered.iterdir()} == {
        "caddy-etc", "compose.yaml", "livekit.secret", "livekit.yaml", "spindle.toml",
    }


@needs_yq
def test_default_render_still_uses_mas(tmp_path):
    out = tmp_path / "out"
    result = deploy(tmp_path, "--render-only", out, mas=True)
    assert result.returncode == 0, result.stderr
    auth = tomllib.loads((out / "spindle.toml").read_text())["auth"]
    assert auth["builtin_oidc"] is False
    assert auth["delegated"]["issuer"] == "https://auth.reilly.asia/"
    assert (out / "mas/config.yaml").is_file()
    assert (out / "compose.yaml").read_text() == (KIT / "compose.yaml").read_text()
    assert (out / "caddy-etc/Caddyfile").read_text() == (KIT / "Caddyfile").read_text()


@needs_yq
@pytest.mark.parametrize("flags", [(), ("--builtin-oidc",)])
def test_caddy_mounts_the_directory_that_holds_the_caddyfile(tmp_path, flags):
    """A single-file bind mount pins the inode, so Caddy kept reading a replaced file (#513)."""
    out = tmp_path / "out"
    result = deploy(tmp_path, "--render-only", out, *flags, mas=not flags)
    assert result.returncode == 0, result.stderr
    volumes = yaml.safe_load((out / "compose.yaml").read_text())["services"]["caddy"]["volumes"]
    assert [v for v in volumes if "/etc/caddy" in v] == ["./caddy-etc:/etc/caddy:ro"]
    assert (out / "caddy-etc/Caddyfile").is_file()


# The VPS is a directory: ssh runs the command here, with /srv/spindle moved to it.
FAKE_SSH = 'cmd=${@: -1}; bash -c "${cmd//\\/srv\\/spindle/$FAKE_VPS}"\n'
FAKE_RSYNC = r'''src=${@: -2:1}; dst=${@: -1}
if [ "${dst#*:}" = /srv/spindle/ ]; then cp -r "$src." "$FAKE_VPS/"; fi
'''
FAKE_DOCKER = r'''case "$*" in
  *"cat /etc/caddy/Caddyfile") cat "${FAKE_CADDY_SEES:-$FAKE_VPS/caddy-etc/Caddyfile}" ;;
  *psql*) cat >/dev/null ;;
esac
'''


@pytest.fixture
def vps(tmp_path, stub_env):
    """(root, ship): a bootstrapped, already restored VPS and a full deploy to it."""
    bindir, env = stub_env
    for name, body in (("ssh", FAKE_SSH), ("rsync", FAKE_RSYNC), ("docker", FAKE_DOCKER)):
        write_stub(bindir, name, body)
    root = tmp_path / "vps"
    for d in ("data", "import", "mas/secrets"):
        (root / d).mkdir(parents=True)
    (root / "data/.restored").touch()
    (root / "import/.mas-restored").touch()
    (root / "pg_superuser.secret").write_text("pg-test\n")

    def ship(**extra):
        return deploy(tmp_path, "vps.invalid", mas=True, env=env | {"FAKE_VPS": str(root)} | extra)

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
def test_deploy_fails_when_caddy_reads_a_stale_caddyfile(vps, tmp_path):
    _, ship = vps
    stale = tmp_path / "stale"
    stale.write_text("stale\n")
    result = ship(FAKE_CADDY_SEES=str(stale))
    assert result.returncode != 0
    assert "does not see" in result.stderr


@pytest.mark.parametrize("args", [("--builtin-oidc", "vps.invalid"), ("vps.invalid", "--builtin-oidc")])
def test_builtin_oidc_never_deploys(tmp_path, args):
    result = deploy(tmp_path, *args, mas=True)
    assert result.returncode == 2
    assert "--render-only" in result.stderr


def test_refuses_a_directory_with_a_mas_render(tmp_path):
    (tmp_path / "out/mas").mkdir(parents=True)
    result = deploy(tmp_path, "--render-only", tmp_path / "out", "--builtin-oidc")
    assert result.returncode == 1
    assert "MAS render" in result.stderr
