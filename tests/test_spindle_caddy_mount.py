"""spindle's Caddy must read the same Caddyfile the host edits (issue #513).

A single-file bind mount keeps the old inode when the host file is replaced, so
the kit mounts the directory caddy-etc/ and keeps ./Caddyfile as a symlink.
"""
import base64
import io
import json
import os
import shutil
import subprocess
import tarfile

import pytest

from conftest import REPO, write_stub

KIT = REPO / "docs/src/servers/spindle-vps"


def test_compose_mounts_the_caddy_config_directory():
    caddy = (KIT / "compose.yaml").read_text().split("\n  spindle:\n")[0]
    assert "- ./caddy-etc:/etc/caddy:ro\n" in caddy
    assert ":/etc/caddy/Caddyfile" not in caddy


@pytest.mark.skipif(shutil.which("jq") is None, reason="jq not installed")
def test_deploy_renders_caddyfile_into_the_mounted_directory(stub_env, tmp_path):
    bindir, env = stub_env
    b64 = base64.b64encode(b"x").decode()

    def item(name, **data):
        return {"metadata": {"namespace": "ess", "name": name}, "data": data}

    generated = ["MAS_SYNAPSE_SHARED_SECRET", "MAS_ENCRYPTION_SECRET", "MAS_RSA_PRIVATE_KEY",
                 "MAS_ECDSA_PRIME256V1_PRIVATE_KEY", "ELEMENT_CALL_LIVEKIT_SECRET"]
    mas = "ess-matrix-authentication-service"
    files = {
        "secrets": [item("ess-generated", **dict.fromkeys(generated, b64)),
                    item(mas, POSTGRES_PASSWORD=b64)],
        "configmaps": [item(mas, **{"mas-config-underrides.yaml": "{}",
                                    "mas-config-overrides.yaml": "{}"})],
    }
    state = tmp_path / "state.tar.gz"
    with tarfile.open(state, "w:gz") as tar:
        for name, items in files.items():
            body = json.dumps({"items": items}).encode()
            info = tarfile.TarInfo(f"./resources/{name}.yaml")
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    backup = tmp_path / "backup"
    for name in ("cluster-state.himachal.tar.gz.age", "s3/postgres/2026-10-25/mas.dump",
                 "s3/postgres/shutdown-export-2026-10-25/ess_ess-spindle-data.tar.gz"):
        (backup / name).parent.mkdir(parents=True, exist_ok=True)
        (backup / name).touch()
    # The fixtures are JSON, so "yq" only has to print its last argument.
    write_stub(bindir, "age", f'cat "{state}"\n')
    write_stub(bindir, "yq", 'cat "${@: -1}"\n')
    env["BACKUP_DIR"] = str(backup)

    out = tmp_path / "out"
    for _ in range(2):  # a second render must not break the link
        r = subprocess.run(["bash", str(KIT / "deploy.sh"), "--render-only", str(out)],
                           env=env, capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr
    mounted = out / "caddy-etc/Caddyfile"
    assert mounted.is_file() and not mounted.is_symlink()
    assert mounted.read_text() == (KIT / "Caddyfile").read_text()
    assert os.readlink(out / "Caddyfile") == "caddy-etc/Caddyfile"
