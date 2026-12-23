"""Oversized release media must split into uploadable, exactly restorable parts."""
import hashlib
import subprocess
import sys
from pathlib import Path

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
