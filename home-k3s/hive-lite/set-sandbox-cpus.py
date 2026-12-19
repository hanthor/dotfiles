#!/usr/bin/env python3
"""Set (or remove) ``sandbox.cpus`` in hive-lite spoke configs.

Immediate mitigation for tuna-os/hive#378: sessions already run in
rootless-podman sandboxes with ``sandbox.memory_mb = 4096``, but neither
live spoke config sets ``sandbox.cpus`` even though the code supports it
(``Sandbox.CPUs`` -> ``spec.CPUs``), so per-session CPU is unlimited.
This sets the per-session cap the k8s quota design in this directory
assumes (2 CPU / 4Gi) on the host, before any k8s move.

There is no checked-in spoke config to edit: code search of tuna-os/hive
found no ``lite/deploy/hive.toml.*`` (2026-12-18), and the live configs
live only on karnataka at ``~/.config/hive-lite/<spoke>/hive.toml``
(0600, alongside env + the GitHub App key). So this script is the
checked-in, reviewable form of the change; merging it applies nothing.

Safe / reversible by construction:

- default is a dry run report only with ``--check``; writes need an
  explicit invocation without ``--check``/``--dry-run``;
- idempotent: a config already at the target value is left untouched
  (no rewrite, no backup);
- before any write, a timestamped ``<file>.bak-<UTC>`` copy is made,
  the new content must parse as TOML with the intended value, the
  write is atomic (temp file + rename) and the original file mode is
  preserved;
- ``--remove`` deletes the ``cpus`` key again (back to unlimited),
  which is the rollback; restoring the ``.bak-*`` copy also works;
- ambiguous configs are refused, never guessed at: duplicate
  ``[sandbox]`` tables, an inline ``sandbox = { ... }`` table, a
  non-integer ``cpus``, or a file that does not parse as TOML.

Usage (on karnataka, as the user that owns the configs):

    set-sandbox-cpus.py --check            # report only, exit 1 if unset
    set-sandbox-cpus.py                    # set cpus = 2 in reef + school
    set-sandbox-cpus.py --cpus 4 reef      # different cap, one spoke
    set-sandbox-cpus.py --remove           # rollback to unlimited
    set-sandbox-cpus.py --file /path/hive.toml

The cap applies to sessions started after the daemon next reads its
config; do not assume hot reload. Restart the spoke unit
(``systemctl --user restart hive-lite@<spoke>``) at a quiet moment, or
let it take effect on the next restart, then verify a new session's
container actually carries the limit (e.g. ``podman inspect`` on the
session container) before calling the mitigation live.
"""
import argparse
import os
import re
import stat
import sys
import tempfile
import tomllib
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_SPOKES = ("reef", "school")
SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*(?:#.*)?$")
KEY_RE = re.compile(r"^(\s*)([A-Za-z0-9_-]+)(\s*=\s*)([^#\n]*?)(\s*(?:#.*)?)$")


class Refuse(Exception):
    """Config shape we will not guess at; operator edits by hand."""


def parse(text, path):
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise Refuse(f"{path}: does not parse as TOML ({e}); not touching it")


def current_cpus(doc, path):
    sandbox = doc.get("sandbox")
    if sandbox is None:
        return None
    if not isinstance(sandbox, dict):
        raise Refuse(f"{path}: [sandbox] is not a table; not touching it")
    cpus = sandbox.get("cpus")
    if cpus is not None and not isinstance(cpus, int):
        raise Refuse(f"{path}: sandbox.cpus is {cpus!r}, not an integer; "
                     "not touching it")
    return cpus


def edit(text, path, cpus):
    """Return new text with sandbox.cpus set to cpus (None = removed).

    Line-based so comments, ordering and unrelated keys are preserved.
    Caller has already validated the document parses.
    """
    lines = text.splitlines(keepends=True)
    section = None          # current table name, None = top level
    sandbox_headers = []    # line indexes of [sandbox]
    cpus_line = None        # line index of cpus inside [sandbox]
    dotted_line = None      # line index of top-level sandbox.cpus = ...
    inline_sandbox = False  # top-level sandbox = { ... }

    for i, line in enumerate(lines):
        m = SECTION_RE.match(line.rstrip("\n"))
        if m:
            section = m.group(1).strip()
            if section == "sandbox":
                sandbox_headers.append(i)
            continue
        if section is None and re.match(
                r"\s*sandbox\s*\.\s*cpus\s*=", line):
            dotted_line = i
            continue
        km = KEY_RE.match(line.rstrip("\n"))
        if not km:
            continue
        key = km.group(2)
        if section is None and key == "sandbox":
            inline_sandbox = True
        elif section == "sandbox" and key == "cpus":
            if cpus_line is not None:
                raise Refuse(f"{path}: duplicate cpus in [sandbox]")
            cpus_line = i

    if len(sandbox_headers) > 1:
        raise Refuse(f"{path}: duplicate [sandbox] tables")
    if inline_sandbox:
        raise Refuse(f"{path}: inline sandbox = {{...}} table; edit by hand")
    if dotted_line is not None and sandbox_headers:
        raise Refuse(f"{path}: both sandbox.cpus and [sandbox] present")

    if cpus is None:  # --remove
        drop = cpus_line if cpus_line is not None else dotted_line
        if drop is None:
            return text
        del lines[drop]
        return "".join(lines)

    if dotted_line is not None:
        lines[dotted_line] = f"sandbox.cpus = {cpus}\n"
        return "".join(lines)
    if cpus_line is not None:
        km = KEY_RE.match(lines[cpus_line].rstrip("\n"))
        comment = km.group(5).strip()
        lines[cpus_line] = f"{km.group(1)}cpus = {cpus}" \
                           + (f"  {comment}" if comment else "") + "\n"
        return "".join(lines)
    if sandbox_headers:
        at = sandbox_headers[0] + 1
        lines.insert(at, f"cpus = {cpus}\n")
        return "".join(lines)
    sep = "" if not text or text.endswith("\n\n") else \
        ("\n" if text.endswith("\n") else "\n\n")
    return text + sep + f"[sandbox]\ncpus = {cpus}\n"


def process(path, cpus, check, dry_run):
    """Returns 'ok' | 'changed' | 'would-change' | 'unset'."""
    if not path.is_file():
        raise Refuse(f"{path}: not found")
    text = path.read_text()
    before = current_cpus(parse(text, path), path)
    if before == cpus:
        print(f"{path}: sandbox.cpus already "
              f"{'unset' if cpus is None else cpus}; no change")
        return "ok"
    if check:
        print(f"{path}: sandbox.cpus is "
              f"{'unset (unlimited)' if before is None else before}, "
              f"target {'unset' if cpus is None else cpus}")
        return "unset"
    new = edit(text, path, cpus)
    after = current_cpus(parse(new, path), path)
    if after != cpus:
        raise Refuse(f"{path}: edit did not produce sandbox.cpus={cpus} "
                     f"(got {after!r}); not writing")
    if dry_run:
        print(f"{path}: would set sandbox.cpus "
              f"{'unset' if before is None else before} -> "
              f"{'unset' if cpus is None else cpus} (dry run)")
        return "would-change"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = path.with_name(f"{path.name}.bak-{stamp}")
    mode = stat.S_IMODE(path.stat().st_mode)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".hive.toml.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(new)
        os.chmod(tmp, mode)
        # Backup first, then atomic rename: at no point is the only
        # copy of the old config gone.
        backup.write_bytes(path.read_bytes())
        os.chmod(backup, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    print(f"{path}: sandbox.cpus "
          f"{'unset' if before is None else before} -> "
          f"{'unset' if cpus is None else cpus} (backup {backup.name})")
    return "changed"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("spokes", nargs="*", default=list(DEFAULT_SPOKES),
                    help="spoke names under ~/.config/hive-lite "
                         f"(default: {' '.join(DEFAULT_SPOKES)})")
    ap.add_argument("--file", action="append", default=[],
                    help="explicit hive.toml path (repeatable); "
                         "overrides spoke names")
    ap.add_argument("--cpus", type=int, default=2,
                    help="per-session CPU cap (default: 2, matching the "
                         "k8s quota design in this directory)")
    ap.add_argument("--remove", action="store_true",
                    help="remove sandbox.cpus (rollback to unlimited)")
    ap.add_argument("--check", action="store_true",
                    help="report only; exit 1 if any config is not at target")
    ap.add_argument("--dry-run", action="store_true",
                    help="show what would change; write nothing")
    a = ap.parse_args(argv)
    if a.cpus < 1:
        ap.error("--cpus must be >= 1 (use --remove for unlimited)")
    target = None if a.remove else a.cpus
    if a.file:
        paths = [Path(p).expanduser() for p in a.file]
    else:
        base = Path.home() / ".config" / "hive-lite"
        paths = [base / spoke / "hive.toml" for spoke in a.spokes]
    results, errors = [], 0
    for path in paths:
        try:
            results.append(process(path, target, a.check, a.dry_run))
        except Refuse as e:
            print(f"refused: {e}", file=sys.stderr)
            errors += 1
    if errors:
        return 2
    if a.check and any(r == "unset" for r in results):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
