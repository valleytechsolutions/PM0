#!/usr/bin/env python3
"""Inventory restrictive-use wording in the exact upstream source checkout.

This is a publication gate, not a license determination. A private build may
carry a report with matches for hardware evaluation; public publishing must
stop until each match has been reviewed and the gate deliberately updated.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess


SOURCE_REPO = "https://github.com/RfidResearchGroup/proxmark3"
RESTRICTED = re.compile(rb"\b(?:for\s+)?non[-\s]?commercial\s+use\s+only\b", re.I)
SHA = re.compile(r"[0-9a-f]{40}\Z")


def scan_paths(root: Path, paths: list[str], commit: str) -> dict:
    """Scan every supplied tracked file, retaining path, line and file hash."""
    root = Path(root).resolve()
    if not SHA.fullmatch(commit):
        raise ValueError("Source commit must be a full lowercase SHA")
    matches = []
    for relative in paths:
        path = (root / relative).resolve()
        if path == root or root not in path.parents:
            raise ValueError(f"Source path escapes checkout: {relative}")
        if not path.is_file():
            raise ValueError(f"Tracked source file is missing: {relative}")
        content = path.read_bytes()
        if b"\0" in content:
            continue
        digest = hashlib.sha256(content).hexdigest()
        for line_number, line in enumerate(content.splitlines(), 1):
            if RESTRICTED.search(line):
                matches.append({
                    "path": Path(relative).as_posix(),
                    "line": line_number,
                    "file_sha256": digest,
                    "text": line.decode("utf-8", errors="replace").strip()[:300],
                })
    return {"format": 1, "source_repo": SOURCE_REPO, "source_commit": commit,
            "matches": sorted(matches, key=lambda item: (item["path"], item["line"]))}


def scan_checkout(root: Path) -> dict:
    root = Path(root).resolve()
    commit = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                            check=True, capture_output=True, text=True).stdout.strip().lower()
    tracked = subprocess.run(["git", "-C", str(root), "ls-files", "-z"],
                             check=True, capture_output=True).stdout
    paths = [os.fsdecode(item) for item in tracked.split(b"\0") if item]
    if not paths:
        raise ValueError("The upstream checkout has no tracked files")
    return scan_paths(root, paths, commit)


def require_clear(report: dict, expected_sha: str) -> None:
    """Refuse public publication when a report is absent, malformed or nonempty."""
    if (report.get("format") != 1 or report.get("source_repo") != SOURCE_REPO
            or report.get("source_commit") != expected_sha or not SHA.fullmatch(expected_sha)
            or not isinstance(report.get("matches"), list)):
        raise ValueError("Upstream notice report is missing or does not match the selected source")
    if report["matches"]:
        paths = ", ".join(sorted({item.get("path", "unknown") for item in report["matches"]}))
        raise ValueError(f"Public redistribution review is required for upstream source: {paths}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--source", type=Path, help="exact checked-out upstream Git tree")
    source.add_argument("--check-report", type=Path, help="existing report to gate publication")
    parser.add_argument("--output", type=Path, help="write a JSON notice inventory")
    parser.add_argument("--sha", help="expected upstream SHA for a publication check")
    args = parser.parse_args()
    if args.source is not None:
        if args.output is None or args.sha is not None:
            parser.error("--source requires --output and cannot use --sha")
        report = scan_checkout(args.source)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"Recorded {len(report['matches'])} restrictive-use notice lines from {report['source_commit']}")
    else:
        if args.sha is None or args.output is not None:
            parser.error("--check-report requires --sha and cannot use --output")
        report = json.loads(args.check_report.read_text(encoding="utf-8"))
        require_clear(report, args.sha)
        print(f"No restrictive-use notices found for {args.sha}")


if __name__ == "__main__":
    main()
