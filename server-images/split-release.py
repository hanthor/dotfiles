#!/usr/bin/env python3
"""Split accepted release media into parts below GitHub's 2 GiB asset limit.

SHA256SUMS keeps the checksums of the whole accepted files; SHA256SUMS.parts
lists the parts. To restore a file:

    cat NAME.part-* > NAME && sha256sum --check --ignore-missing SHA256SUMS

Files are split in place from the end, so the extra disk space needed is one
part, not a second copy of the media. Run on a disposable copy: an interrupted
split leaves a truncated file.
"""
import argparse
import hashlib
from pathlib import Path
import shutil

CHUNK = 8 * 1024**2


def digest(*paths):
    result = hashlib.sha256()
    for path in paths:
        with path.open("rb") as source:
            while chunk := source.read(CHUNK):
                result.update(chunk)
    return result.hexdigest()


def split(path, part_size):
    count = -(-path.stat().st_size // part_size)
    width = max(2, len(str(count - 1)))  # glob order must equal numeric order
    parts = [path.with_name(f"{path.name}.part-{i:0{width}d}") for i in range(count)]
    with path.open("r+b") as source:
        for index in range(count - 1, 0, -1):
            source.seek(index * part_size)
            with parts[index].open("xb") as part:
                shutil.copyfileobj(source, part, CHUNK)
            source.truncate(index * part_size)
    path.rename(parts[0])
    return parts


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("release", type=Path)
    parser.add_argument("--part-size", type=int, default=1900 * 1024**2, help="bytes")
    args = parser.parse_args()
    if args.part_size < 1:
        parser.error("--part-size must be positive")

    accepted = {}
    for line in (args.release / "SHA256SUMS").read_text().splitlines():
        checksum, name = line.split(maxsplit=1)
        accepted[name.removeprefix("*")] = checksum

    oversized = sorted(p for p in args.release.iterdir()
                       if p.is_file() and p.stat().st_size > args.part_size)
    # Check every file before changing any of them.
    for path in oversized:
        if path.name not in accepted:
            raise SystemExit(f"{path.name}: no entry in SHA256SUMS")
        if digest(path) != accepted[path.name]:
            raise SystemExit(f"{path.name}: does not match SHA256SUMS")

    lines = []
    for path in oversized:
        parts = split(path, args.part_size)
        if digest(*parts) != accepted[path.name]:
            raise SystemExit(f"{path.name}: parts do not restore the accepted file")
        lines += [f"{digest(part)}  {part.name}\n" for part in parts]
        print(f"{path.name}: {len(parts)} parts")
    if lines:
        (args.release / "SHA256SUMS.parts").write_text("".join(lines))


if __name__ == "__main__":
    main()
