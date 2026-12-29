"""Oversized release media must split into uploadable, exactly restorable parts."""
import hashlib
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "server-images" / "split-release.py"
LIMIT = 1000


def split(release):
    return subprocess.run(
        [sys.executable, SCRIPT, release, "--part-size", str(LIMIT)],
        text=True, capture_output=True,
    )


def make_release(tmp_path, **sizes):
    lines = []
    contents = {}
    for name, size in sizes.items():
        name = name.replace("_", ".")
        data = bytes((i * 7 + i // 251) % 256 for i in range(size))
        (tmp_path / name).write_bytes(data)
        contents[name] = data
        lines.append(f"{hashlib.sha256(data).hexdigest()}  {name}\n")
    (tmp_path / "SHA256SUMS").write_text("".join(lines))
    return contents


def test_documented_cat_and_checksums_restore_the_accepted_file(tmp_path):
    # 12 parts also proves that shell glob order is numeric order.
    contents = make_release(tmp_path, starter_iso=11 * LIMIT + 1, small_json=LIMIT)
    accepted_sums = (tmp_path / "SHA256SUMS").read_text()

    result = split(tmp_path)

    assert result.returncode == 0, result.stderr
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        ["SHA256SUMS", "SHA256SUMS.parts", "small.json"]
        + [f"starter.iso.part-{i:02d}" for i in range(12)]
    )
    assert all(p.stat().st_size <= LIMIT for p in tmp_path.glob("*.part-*"))
    assert (tmp_path / "SHA256SUMS").read_text() == accepted_sums
    restore = subprocess.run(
        "sha256sum --check SHA256SUMS.parts && cat starter.iso.part-* > starter.iso"
        " && sha256sum --check SHA256SUMS",
        shell=True, cwd=tmp_path, text=True, capture_output=True,
    )
    assert restore.returncode == 0, restore.stderr
    assert (tmp_path / "starter.iso").read_bytes() == contents["starter.iso"]


def test_exact_multiple_has_no_empty_part(tmp_path):
    make_release(tmp_path, a_iso=2 * LIMIT)
    assert split(tmp_path).returncode == 0
    assert [p.stat().st_size for p in sorted(tmp_path.glob("a.iso.part-*"))] == [LIMIT, LIMIT]


def test_small_release_is_unchanged(tmp_path):
    make_release(tmp_path, a_iso=LIMIT)
    assert split(tmp_path).returncode == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["SHA256SUMS", "a.iso"]


def test_file_that_differs_from_its_accepted_checksum_is_left_whole(tmp_path):
    make_release(tmp_path, a_iso=3 * LIMIT)
    changed = b"x" * 3 * LIMIT
    (tmp_path / "a.iso").write_bytes(changed)
    result = split(tmp_path)
    assert result.returncode != 0
    assert "a.iso" in result.stderr
    assert (tmp_path / "a.iso").read_bytes() == changed
    assert not list(tmp_path.glob("*.part*"))


def test_file_without_an_accepted_checksum_is_refused(tmp_path):
    make_release(tmp_path)
    (tmp_path / "a.iso").write_bytes(b"x" * 3 * LIMIT)
    result = split(tmp_path)
    assert result.returncode != 0
    assert "a.iso: no entry in SHA256SUMS" in result.stderr
    assert (tmp_path / "a.iso").exists()


def test_one_bad_file_leaves_every_file_whole(tmp_path):
    contents = make_release(tmp_path, a_iso=3 * LIMIT, b_iso=3 * LIMIT)
    (tmp_path / "b.iso").write_bytes(b"x" * 3 * LIMIT)
    result = split(tmp_path)
    assert result.returncode != 0
    assert "b.iso: does not match SHA256SUMS" in result.stderr
    assert (tmp_path / "a.iso").read_bytes() == contents["a.iso"]
    assert not list(tmp_path.glob("*.part*"))


@pytest.fixture
def split_mod():
    spec = importlib.util.spec_from_file_location("split_release", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_parts_that_do_not_restore_the_file_are_refused(split_mod, tmp_path, monkeypatch):
    make_release(tmp_path, a_iso=3 * LIMIT)
    real_split = split_mod.split

    def damaged_split(path, part_size):
        parts = real_split(path, part_size)
        parts[-1].write_bytes(b"x" * LIMIT)
        return parts

    monkeypatch.setattr(split_mod, "split", damaged_split)
    monkeypatch.setattr(sys, "argv", ["split-release.py", str(tmp_path), "--part-size", str(LIMIT)])
    with pytest.raises(SystemExit, match="a.iso: parts do not restore the accepted file"):
        split_mod.main()
    assert not (tmp_path / "SHA256SUMS.parts").exists()


def test_default_part_size_is_below_the_github_asset_limit(split_mod, tmp_path, monkeypatch):
    github_limit = 2 * 1024**3
    with (tmp_path / "a.iso").open("wb") as media:
        media.truncate(github_limit)  # sparse
    (tmp_path / "SHA256SUMS").write_text("accepted  a.iso\n")
    # Other tests cover the checksums; hashing 2 GiB here would only be slow.
    monkeypatch.setattr(split_mod, "digest", lambda *paths: "accepted")
    monkeypatch.setattr(sys, "argv", ["split-release.py", str(tmp_path)])
    split_mod.main()
    sizes = [part.stat().st_size for part in tmp_path.glob("a.iso.part-*")]
    assert sum(sizes) == github_limit
    assert max(sizes) < github_limit
