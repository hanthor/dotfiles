import shutil
import subprocess

import pytest
import yaml

from conftest import REPO, write_stub

pytestmark = pytest.mark.skipif(shutil.which("yq") is None, reason="yq not installed")

BROKER_URL = "http://100.113.75.88:8765"

OMP_STUB = """\
case "$1 $2" in
  "--version "*) echo omp/0 ;;
  "plugin list") echo '["omp-kiro-provider"]' ;;
  "auth-broker status") echo "OK stub" ;;
esac
exit 0
"""


def run_unit(env):
    env = {**env, "DOTFILES_DIR": str(REPO), "UNITS_NO_SECRETS": "1"}
    return subprocess.run(
        ["bash", str(REPO / "units/omp.sh")], env=env, capture_output=True, text=True
    )


def broker_url(home):
    cfg = yaml.safe_load((home / ".omp/agent/config.yml").read_text())
    return cfg["auth"]["broker"]["url"]


@pytest.fixture
def env(stub_env):
    bindir, env = stub_env
    write_stub(bindir, "omp", OMP_STUB)
    env.pop("CLOUDFLARE_ACCOUNT_ID", None)
    return env


def snapshot(home):
    paths = [".omp/agent/config.yml", ".config/omp/kiro.json", ".local/bin/omp-route"]
    return {p: (home / p).read_bytes() for p in paths}


def test_fresh_home_is_configured(env, tmp_path):
    home = tmp_path / "home"
    r = run_unit(env)
    assert r.returncode == 0, r.stdout + r.stderr
    # himachal regression: ~/.config did not exist and the role aborted.
    assert (home / ".config/omp/kiro.json").is_file()
    assert (home / ".local/bin/omp-route").stat().st_mode & 0o111
    assert broker_url(home) == BROKER_URL
    assert (home / ".omp/agent/config.yml").stat().st_mode & 0o777 == 0o600
    assert "PARTIAL:" in r.stdout


def test_second_run_changes_nothing(env, tmp_path):
    home = tmp_path / "home"
    assert run_unit(env).returncode == 0
    before = snapshot(home)
    assert run_unit(env).returncode == 0
    assert snapshot(home) == before


def test_failing_step_does_not_stop_later_steps(env, tmp_path):
    home = tmp_path / "home"
    (home / ".claude").write_text("not a directory")
    r = run_unit(env)
    assert r.returncode == 1
    assert "FAIL  claude skill links" in r.stdout
    assert (home / ".config/omp/kiro.json").is_file()
    assert broker_url(home) == BROKER_URL


ACCOUNT_ID = "0123456789abcdef0123456789abcdef"
FREE_CHAIN = ["workers-ai/@cf/zai-org/glm-4.7-flash", "workers-ai/@cf/openai/gpt-oss-120b"]


def load(path):
    return yaml.safe_load(path.read_text())


def test_workers_ai_provider_and_free_chain(env, tmp_path):
    home = tmp_path / "home"
    models = home / ".omp/agent/models.yml"
    models.parent.mkdir(parents=True)
    models.write_text("providers:\n  lemonade:\n    baseUrl: http://localhost:8000/v1\n")
    r = run_unit({**env, "CLOUDFLARE_ACCOUNT_ID": ACCOUNT_ID, "CLOUDFLARE_API_TOKEN": "cf-secret"})
    assert r.returncode == 0, r.stdout + r.stderr
    providers = load(models)["providers"]
    assert providers["lemonade"]["baseUrl"] == "http://localhost:8000/v1"
    provider = providers["workers-ai"]
    assert provider["baseUrl"] == f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT_ID}/ai/v1"
    assert provider["apiKey"] == "CLOUDFLARE_API_TOKEN"
    cfg = load(home / ".omp/agent/config.yml")
    assert cfg["retry"]["fallbackChains"]["free"] == FREE_CHAIN
    assert cfg["modelRoles"]["free"] == FREE_CHAIN[0]
    assert cfg["modelRoles"]["default"].startswith("anthropic/")
    assert "workers-ai/*" in cfg["enabledModels"]
    assert [f"workers-ai/{m['id']}" for m in provider["models"]] == FREE_CHAIN
    assert models.stat().st_mode & 0o777 == 0o600
    assert "cf-secret" not in models.read_text() + r.stdout + r.stderr

    # The update timer has no account ID in its environment: keep what is there.
    before = (models.read_bytes(), (home / ".omp/agent/config.yml").read_bytes())
    assert run_unit(env).returncode == 0
    assert (models.read_bytes(), (home / ".omp/agent/config.yml").read_bytes()) == before


def test_no_free_chain_without_account_id(env, tmp_path):
    # omp warns at every start about a chain whose models it does not know.
    r = run_unit(env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "CLOUDFLARE_ACCOUNT_ID" in r.stdout
    assert not (tmp_path / "home/.omp/agent/models.yml").exists()
    assert "free" not in load(tmp_path / "home/.omp/agent/config.yml")["retry"]["fallbackChains"]


def test_malformed_account_id_is_refused(env, tmp_path):
    r = run_unit({**env, "CLOUDFLARE_ACCOUNT_ID": "not-an-id"})
    assert r.returncode == 1
    assert "FAIL  workers-ai provider" in r.stdout
    assert not (tmp_path / "home/.omp/agent/models.yml").exists()
    assert broker_url(tmp_path / "home") == BROKER_URL
