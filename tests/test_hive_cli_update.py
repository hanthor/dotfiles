"""Target selection in hive-cli-update.sh, run against a stub kubectl."""
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "talos-k8s/hive/ops/scripts/hive-cli-update.sh"

KUBECTL = """#!/bin/sh
echo "$*" >> "$KUBECTL_LOG"
case "$1" in
  get) echo hive-0 ;;
  exec) echo 1.0.0 ;;
esac
"""


@pytest.mark.parametrize(
    ("targets", "updates"),
    [
        pytest.param(None, ["pi update --self"] * 2, id="unset-defaults-to-pi"),
        pytest.param("", [], id="empty-disables"),
        pytest.param("codex", ["codex update"] * 2, id="explicit"),
    ],
)
def test_update_targets(tmp_path, targets, updates):
    stub = tmp_path / "kubectl"
    stub.write_text(KUBECTL)
    stub.chmod(0o755)
    log = tmp_path / "kubectl.log"
    env = {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "KUBECTL_LOG": str(log),
        "HIVE_CLI_UPDATE_NAMESPACES": "ns-a ns-b",
    }
    if targets is not None:
        env["HIVE_CLI_UPDATE_TARGETS"] = targets

    result = subprocess.run(["bash", str(SCRIPT), "update"], env=env, capture_output=True, text=True)

    assert result.returncode == 0, result.stderr
    calls = log.read_text().splitlines()
    assert [c.split("timeout 240 ")[1] for c in calls if "timeout 240 " in c] == updates
