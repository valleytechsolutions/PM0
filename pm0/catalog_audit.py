"""Read-only inventory and provenance checks for an offline PM0 catalog.

This module never starts the Proxmark client, opens a device, imports upstream
scripts, repairs a bundle, or contacts a network service. Reference exports must
be collected separately from the intended client. Inventory agreement is not
evidence that a command or script works on hardware.
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import sys

from .catalog import (_ANSI, _DIVIDER, _script_files, load_catalog, load_reconciled_catalog,
                      parse_fulltext, parse_markdown)


_SOURCE_REPO = "https://github.com/RfidResearchGroup/proxmark3"
_LIMIT = 32 * 1024 * 1024


def _read_text(path: Path) -> str:
    if path.stat().st_size > _LIMIT:
        raise ValueError(f"Audit input exceeds {_LIMIT} bytes: {path.name}")
    return path.read_text(encoding="utf-8-sig")


def _digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def _inside(root: Path, relative: str) -> Path | None:
    """Accept portable bundle-relative paths without following an escape."""
    if not isinstance(relative, str) or not relative or "\x00" in relative:
        return None
    portable = relative.replace("\\", "/")
    if (portable.startswith("/") or PureWindowsPath(relative).drive
            or any(part in {"", ".", ".."} for part in portable.split("/"))):
        return None
    path = (root / portable).resolve()
    return path if root in path.parents else None


def audit_catalog(source_root: Path, *, catalog_path: Path | None = None,
                  markdown_path: Path | None = None,
                  fulltext_path: Path | None = None) -> dict:
    """Inspect the cached inventory; optionally compare two offline exports.

    The manifest checks are deliberately scoped to the catalog, client binary,
    and discovered script sources. Use PM0's bundle verifier for all bundle files.
    Supplied reference exports are hashed for repeatability but are not treated
    as authenticated statements of which client produced them.
    """
    if (markdown_path is None) != (fulltext_path is None):
        raise ValueError("Supply both --markdown and --fulltext, or neither")
    root = Path(source_root).resolve()
    path = Path(catalog_path).resolve() if catalog_path is not None else root / "pm0-catalog.json"
    if catalog_path is None and root not in path.resolve().parents:
        raise ValueError("Bundle catalog escapes its source tree")
    raw = json.loads(_read_text(path))
    if not isinstance(raw, dict) or raw.get("format") != 1 or not isinstance(raw.get("entries"), list):
        raise ValueError("Unsupported PM0 command catalog")
    missing_fulltext = raw.get("missing_fulltext", [])
    if not isinstance(missing_fulltext, list) or not all(isinstance(value, str) for value in missing_fulltext):
        raise ValueError("Invalid missing_fulltext list")
    for entry in raw["entries"]:
        if (not isinstance(entry, dict) or
                not all(isinstance(entry.get(key), str) for key in ("path", "kind", "summary", "help_text"))):
            raise ValueError("Catalog entries need text path, kind, summary, and help_text fields")

    issues = []

    def issue(code, detail, *, severity="error", paths=()):
        issues.append({"code": code, "severity": severity, "detail": detail,
                       "paths": sorted(set(paths))})

    entries = raw["entries"]
    commands = [entry for entry in entries if entry["kind"] == "command"]
    scripts = [entry for entry in entries if entry["kind"] == "script"]
    command_names = {entry["path"] for entry in commands}
    script_names = {entry["path"] for entry in scripts}
    if not commands:
        issue("no_commands", "Catalog contains no commands")
    for kind, items in (("command", commands), ("script", scripts)):
        counts = Counter(entry["path"] for entry in items)
        duplicate = [name for name, count in counts.items() if count > 1]
        if duplicate:
            issue("duplicate_" + kind, "Catalog repeats paths within one entry type", paths=duplicate)
    unknown = [entry["path"] for entry in entries if entry["kind"] not in {"command", "script"}]
    if unknown:
        issue("unknown_entry_kind", "Catalog has unsupported entry types", paths=unknown)
    invalid_names = [entry["path"] for entry in entries
                     if not entry["path"].strip() or entry["path"] != entry["path"].strip()
                     or any(ord(char) < 32 for char in entry["path"])]
    if invalid_names:
        issue("invalid_path", "Catalog paths contain whitespace-only names or control characters", paths=invalid_names)
    invalid_offline = [entry["path"] for entry in commands
                       if entry.get("available_offline") is not None and type(entry["available_offline"]) is not bool]
    if invalid_offline:
        issue("invalid_offline_flag", "Command device-requirement metadata must be true, false, or unknown", paths=invalid_offline)
    no_help = {entry["path"] for entry in commands if not entry["help_text"].strip()}
    missing_help = no_help | (set(missing_fulltext) & command_names)
    if missing_help:
        issue("missing_full_help", "Full upstream help is unavailable for these commands",
              severity="warning", paths=missing_help)
    if set(missing_fulltext) - command_names:
        issue("orphan_missing_help", "Missing-help metadata names commands absent from the catalog",
              paths=set(missing_fulltext) - command_names)

    actual_files = _script_files(root)
    actual = {}
    for _, source, relative in actual_files:
        actual.setdefault(relative.as_posix(), []).append(source.resolve())
    collisions = [name for name, files in actual.items() if len(files) > 1]
    if collisions:
        issue("script_path_collision", "Different script roots contain the same relative path", paths=collisions)
    if actual.keys() - script_names:
        issue("unindexed_script", "Script files exist but are absent from the cached catalog",
              paths=actual.keys() - script_names)
    if script_names - actual.keys():
        issue("missing_script", "Catalog script paths have no matching source file",
              paths=script_names - actual.keys())
    checked_sources = {source.resolve() for _, source, _ in actual_files}
    source_errors = []
    for entry in scripts:
        source = _inside(root, entry.get("source_file"))
        if source is None or source not in actual.get(entry["path"], ()):
            source_errors.append(entry["path"])
        else:
            checked_sources.add(source)
    if source_errors:
        issue("script_source_mismatch", "Script provenance is missing, unsafe, or disagrees with its indexed path",
              paths=source_errors)
    audit_errors = [entry["path"] for entry in scripts if entry.get("script_audit_error")]
    if audit_errors:
        issue("script_static_audit_error", "Static import analysis reported an error; execution was not tested",
              severity="warning", paths=audit_errors)

    # Interpret helper status using current PM0 rules, not possibly stale JSON
    # metadata. Invalid source metadata has already been reported above.
    library_count = None
    effective = {"status": "unavailable", "commands": None, "scripts": None, "added_script_paths": []}
    if not source_errors:
        try:
            catalog = load_catalog(path, root)
            library_count = sum(entry.script_execution == "library_only" for entry in catalog.entries)
            view = load_reconciled_catalog(path, root)
            effective.update(status="available", commands=sum(item.kind == "command" for item in view.entries),
                             scripts=sum(item.kind == "script" for item in view.entries),
                             added_script_paths=sorted(item.path for item in view.entries
                                                       if item.kind == "script" and item.path not in script_names))
            for item in issues:
                if item["code"] == "unindexed_script":
                    item["severity"] = "warning"
                    item["detail"] = "Cached catalog omits these scripts; PM0 adds them to its current view without changing the bundle"
        except (KeyError, TypeError, ValueError, OSError):
            issue("invalid_script_metadata", "Script dependency metadata could not be loaded")

    provenance = {"status": "unavailable", "repository": None, "source_sha": None,
                  "files_checked": 0, "scope": "catalog, client binary, discovered script sources"}
    manifest_path = root / "pm0-manifest.json"
    if manifest_path.is_file():
        if root not in manifest_path.resolve().parents:
            raise ValueError("Bundle manifest escapes its source tree")
        manifest = json.loads(_read_text(manifest_path))
        if not isinstance(manifest, dict):
            raise ValueError("Invalid bundle manifest")
        source = manifest.get("source", {})
        inventory = manifest.get("files", {})
        valid = (manifest.get("schema") == 1 and isinstance(source, dict)
                 and source.get("repository") == _SOURCE_REPO
                 and isinstance(source.get("sha"), str)
                 and re.fullmatch(r"[0-9a-fA-F]{40}", source["sha"]) is not None
                 and isinstance(inventory, dict))
        provenance["status"] = "invalid"
        if not valid:
            issue("manifest_provenance", "Manifest does not identify a valid pinned RRG source and file inventory")
        else:
            provenance.update(repository=source["repository"], source_sha=source["sha"].lower())
            failed = []
            for source_path in sorted(checked_sources | {path, root / "client/proxmark3"}):
                try:
                    relative = source_path.relative_to(root).as_posix()
                except ValueError:
                    failed.append("catalog outside selected bundle")
                    continue
                expected = inventory.get(relative)
                if (not isinstance(expected, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected)
                        or not source_path.is_file() or root not in source_path.resolve().parents
                        or _digest(source_path) != expected.lower()):
                    failed.append(relative)
                else:
                    provenance["files_checked"] += 1
            if failed:
                issue("manifest_file_mismatch", "Audited files are missing from the manifest or do not match their hashes", paths=failed)
            else:
                provenance["status"] = "hashes_match"
    else:
        issue("manifest_missing", "No bundle manifest; source revision and file hashes cannot be checked", severity="warning")

    reference = {"status": "not_compared", "command_count": None,
                 "binding": "Caller-supplied exports; this audit does not execute or authenticate their producing client"}
    if markdown_path is not None:
        markdown, fulltext = _read_text(Path(markdown_path)), _read_text(Path(fulltext_path))
        rows, blocks = parse_markdown(markdown), parse_fulltext(fulltext)
        expected_commands = rows.keys() | blocks.keys()
        reference.update(status="compared", command_count=len(expected_commands),
                         markdown_sha256=_digest(Path(markdown_path)), fulltext_sha256=_digest(Path(fulltext_path)))
        if not rows or not blocks:
            issue("empty_reference", "Both client exports must contain parseable commands")
        absent_blocks = (expected_commands & command_names) - blocks.keys()
        if absent_blocks - missing_help:
            issue("reference_missing_full_help", "Reference exports do not contain full help for these indexed commands",
                  severity="warning", paths=absent_blocks - missing_help)
            missing_help.update(absent_blocks)
        changed_help = [entry["path"] for entry in commands
                        if entry["path"] in blocks and entry["help_text"].strip() != blocks[entry["path"]][1].strip()]
        if changed_help:
            issue("reference_help_differs", "Cached help differs from the supplied fulltext export",
                  severity="warning", paths=changed_help)
        row_names = [name for line in markdown.splitlines() for name in parse_markdown(line)]
        full_names = [name for block in _DIVIDER.split(_ANSI.sub("", fulltext)) for name in parse_fulltext(block)]
        for label, names in (("markdown", row_names), ("fulltext", full_names)):
            duplicate = [name for name, count in Counter(names).items() if count > 1]
            if duplicate:
                issue("duplicate_reference_" + label, "Reference export repeats command paths", paths=duplicate)
        for code, detail, names in (
            ("unindexed_command", "Reference exports contain commands absent from the catalog", expected_commands - command_names),
            ("extra_command", "Catalog contains commands absent from both reference exports", command_names - expected_commands),
        ):
            if names:
                issue(code, detail, paths=names)

    return {
        "schema": 1,
        "status": "issues_found" if any(item["severity"] == "error" for item in issues) else "checked",
        "counts": {"entries": len(entries), "commands": len(commands), "unique_commands": len(command_names),
                   "commands_without_device": sum(item.get("available_offline") is True for item in commands),
                   "commands_requiring_device": sum(item.get("available_offline") is False for item in commands),
                   "commands_device_requirement_unknown": sum(item.get("available_offline") is None for item in commands),
                   "scripts": len(scripts), "unique_scripts": len(script_names), "script_files": len(actual_files),
                   "library_only_scripts": library_count, "commands_without_full_help": len(missing_help),
                   "scripts_by_extension": dict(sorted(Counter(source.suffix.lower() for _, source, _ in actual_files).items()))},
        "catalog_sha256": _digest(path),
        "current_pm0_view": effective,
        "provenance": provenance,
        "reference": reference,
        "issues": issues,
        "limitations": ["Catalog coverage does not verify command or script execution, dependencies, graphics, or hardware behavior.",
                        "Upstream offline flags describe use without an attached Proxmark, not Internet availability.",
                        "Manifest hash agreement establishes local consistency, not publisher authenticity or whole-bundle verification.",
                        "Without both reference exports, command inventory completeness is not checked."],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="selected upstream bundle root")
    parser.add_argument("--catalog", type=Path, help="default: <source>/pm0-catalog.json")
    parser.add_argument("--markdown", type=Path, help="saved --markdown export from the intended client")
    parser.add_argument("--fulltext", type=Path, help="saved --fulltext export from the same client")
    parser.add_argument("--output", type=Path, help="write a JSON report; stdout is used when omitted")
    parser.add_argument("--strict", action="store_true", help="also fail on warnings or an unperformed command comparison")
    args = parser.parse_args(argv)
    try:
        report = audit_catalog(args.source, catalog_path=args.catalog,
                               markdown_path=args.markdown, fulltext_path=args.fulltext)
        content = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
        if args.output:
            destination = args.output.resolve()
            root = args.source.resolve()
            if destination == root or root in destination.parents or destination in {
                candidate.resolve() for candidate in (args.catalog, args.markdown, args.fulltext) if candidate is not None
            }:
                raise ValueError("Write the report outside the selected bundle and input files")
            destination.write_text(content, encoding="utf-8")
        else:
            print(content, end="")
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        print(f"Catalog audit failed: {exc}", file=sys.stderr)
        return 2
    return int(report["status"] == "issues_found" or
               (args.strict and (report["issues"] or report["reference"]["status"] != "compared")))


if __name__ == "__main__":
    raise SystemExit(main())
