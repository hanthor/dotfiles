"""Stalwart keeps its config in a registry that upgrades migrate, so Renovate may
propose bumps but a person merges them, after the backup in the runbook (#507)."""

import json

from conftest import REPO

IMAGE = "docker.io/stalwartlabs/stalwart"
RUNBOOK = "docs/src/servers/stalwart-upgrade.md"


def effective_rule():
    """Merge the rules a Stalwart bump in home-k3s/ matches; later rules win."""
    merged = {}
    for rule in json.loads((REPO / "renovate.json").read_text())["packageRules"]:
        if IMAGE in rule.get("matchPackageNames", [IMAGE]) and set(
            rule.get("matchFileNames", ["**"])
        ) & {"**", "home-k3s/**"} and "matchDepNames" not in rule:
            merged.update(rule)
    return merged


def test_stalwart_bumps_are_pinned_separate_and_never_automerged():
    rule = effective_rule()
    assert rule["matchPackageNames"] == [IMAGE]
    assert rule["automerge"] is False
    # config:recommended does not pin container digests.
    assert rule["pinDigests"] is True
    # Not in the grouped home-k3s PR: this one needs a backup first.
    assert rule["groupName"] is None


def test_stalwart_pr_links_the_published_runbook():
    assert any(RUNBOOK in note for note in effective_rule()["prBodyNotes"])
    assert (REPO / RUNBOOK).is_file()
    summary = (REPO / "docs/src/SUMMARY.md").read_text()
    assert "(servers/stalwart-upgrade.md)" in summary
