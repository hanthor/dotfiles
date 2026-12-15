"""roles/pi/files/skills/noto-emoji/scripts/emoji-url.mjs: emoji -> Noto GIF CDN URL."""
import json
import shutil
import subprocess

import pytest

from conftest import REPO

SCRIPT = REPO / "roles/pi/files/skills/noto-emoji/scripts/emoji-url.mjs"
BASE = "https://fonts.gstatic.com/s/e/notoemoji/latest"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def run(*args, stdin=""):
    return subprocess.run(
        ["node", str(SCRIPT), *args],
        input=stdin,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def test_single_argument_prints_bare_url():
    assert run("🐟") == f"{BASE}/1f41f/512.gif\n"


def test_multi_codepoint_emoji_joins_codepoints_with_underscore():
    # woman + ZWJ + laptop: every codepoint stays, lowercase hex, no padding
    assert run("👩‍💻") == f"{BASE}/1f469_200d_1f4bb/512.gif\n"


def test_low_codepoint_is_not_zero_padded():
    assert run("©") == f"{BASE}/a9/512.gif\n"


def test_several_arguments_print_json_map_keyed_by_emoji():
    out = json.loads(run("🐟", "🧰"))
    assert out == {
        "🐟": f"{BASE}/1f41f/512.gif",
        "🧰": f"{BASE}/1f9f0/512.gif",
    }


def test_stdin_single_emoji_prints_bare_url():
    assert run(stdin="🐟\n") == f"{BASE}/1f41f/512.gif\n"


def test_stdin_several_emoji_print_json_and_skip_whitespace():
    out = json.loads(run(stdin="🐟 🧰\n"))
    assert out == {
        "🐟": f"{BASE}/1f41f/512.gif",
        "🧰": f"{BASE}/1f9f0/512.gif",
    }


def test_stdin_splits_per_codepoint_so_sequences_are_not_kept_whole():
    # Documents current behaviour: piped input is walked one codepoint at a
    # time, so a ZWJ sequence is only reachable through argv.
    out = json.loads(run(stdin="👩‍💻"))
    assert set(out) == {"👩", "‍", "💻"}
