import json
import shutil
import subprocess

import pytest
import yaml

from conftest import REPO

pytestmark = pytest.mark.skipif(shutil.which("yq") is None, reason="yq not installed")


def run_unit(env):
    env = {**env, "DOTFILES_DIR": str(REPO)}
    return subprocess.run(
        ["bash", str(REPO / "units/local-llm.sh")], env=env, capture_output=True, text=True
    )


def test_merges_without_losing_existing_settings(stub_env, tmp_path):
    _, env = stub_env
    home = tmp_path / "home"
    (home / ".omp/agent").mkdir(parents=True)
    (home / ".omp/agent/config.yml").write_text("enabledModels: [local/*]\n")
    (home / ".omp/agent/models.yml").write_text("providers:\n  lemonade:\n    auth: none\n")
    (home / ".config/opencode").mkdir(parents=True)
    (home / ".config/opencode/opencode.json").write_text('{"model": "a/b"}')

    for _ in range(2):
        r = run_unit(env)
        assert r.returncode == 0, r.stdout + r.stderr

    models = yaml.safe_load((home / ".omp/agent/models.yml").read_text())
    assert set(models["providers"]) == {"lemonade", "karnataka"}
    cfg = yaml.safe_load((home / ".omp/agent/config.yml").read_text())
    assert cfg["enabledModels"] == ["local/*", "karnataka/*"]
    opencode = json.loads((home / ".config/opencode/opencode.json").read_text())
    assert opencode["model"] == "a/b"
    assert "karnataka" in opencode["providers"]
    assert "karnataka" in json.loads((home / ".pi/agent/models.json").read_text())["providers"]
