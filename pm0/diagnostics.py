"""Local PM0 readiness checks without opening a Proxmark or using the network."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys

from . import __version__
from .backend import discover_usb, find_client, usb_access
from .updater import BundleError, active_bundle, load_manifest


def _radio_status() -> dict:
    if not shutil.which("bluetoothctl"):
        return {"status": "unavailable", "detail": "Install BlueZ to use Bluetooth."}
    try:
        result = subprocess.run(["bluetoothctl", "show"], capture_output=True,
                                text=True, timeout=4, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return {"status": "unavailable", "detail": "Bluetooth controller query failed or timed out."}
    # Never copy controller output: it includes the host's name and MAC.
    text = result.stdout or ""
    powered = re.search(r"^\s*Powered:\s*(yes|no)\s*$", text, re.M)
    if result.returncode or powered is None:
        return {"status": "unavailable", "detail": "No readable Bluetooth controller. Check the Bluetooth service."}
    return {"status": "ready" if powered.group(1) == "yes" else "off",
            "detail": "Radio powered on." if powered.group(1) == "yes" else "Turn on the Bluetooth radio."}


def collect_diagnostics(verify_bundle: bool = False, check_radio: bool = True) -> dict:
    """Return a shareable report containing no paths, IDs, credentials or logs.

    Checks only inspect files, access permissions and local controller state.
    They do not connect to devices, pair, flash, or establish runtime acceptance.
    A client override can differ from the selected bundle; report that explicitly.
    """
    report = {
        "schema": 1,
        "pm0_version": __version__,
        "platform": {"system": platform.system(), "architecture": platform.machine(),
                     "python": platform.python_version()},
        "client": {"available": False, "matches_selected_bundle": False},
        "bundle": {"status": "missing", "files_verified": False},
        "usb": {"candidates": 0, "accessible": 0},
        "bluetooth": {"status": "not_checked"},
        "limits": "Readiness checks only; hardware, commands and firmware updates are not verified by this report.",
    }
    try:
        client = find_client()
    except (OSError, RuntimeError, ValueError):
        client = None
        report["client"]["detail"] = "Client discovery failed. Check the installation and selected bundle."
    report["client"]["available"] = client is not None
    try:
        bundle = active_bundle()
        if bundle:
            report["client"]["matches_selected_bundle"] = (
                client is not None and client.resolve() == bundle.client.resolve())
            if verify_bundle:
                bundle = load_manifest(bundle.path, verify_files=True, expected_sha=bundle.sha)
            channel = bundle.channel if bundle.channel in ("master", "stable", "prerelease") else "unknown"
            report["bundle"] = {"status": "verified" if verify_bundle else "metadata_valid", "sha": bundle.sha,
                                "channel": channel, "files_verified": verify_bundle}
    except (BundleError, OSError, ValueError):
        # Errors can contain paths, archive members, or user-controlled text.
        report["bundle"] = {"status": "invalid", "files_verified": False,
                            "detail": "Selected bundle could not be validated. Check or reimport a trusted bundle."}
    try:
        candidates = discover_usb()
        report["usb"]["candidates"] = len(candidates)
        report["usb"]["accessible"] = sum(
            access.readable and access.writable for access in (usb_access(item.port) for item in candidates))
    except OSError:
        report["usb"]["detail"] = "USB candidate listing could not be read."
    if check_radio:
        report["bluetooth"] = _radio_status()
    return report


def format_diagnostics(report: dict) -> str:
    client, bundle, usb, radio = (report[name] for name in ("client", "bundle", "usb", "bluetooth"))
    lines = [f"PM0 {report['pm0_version']}",
             f"{report['platform']['system']} / {report['platform']['architecture']}",
             f"Python {report['platform']['python']}",
             "Client: " + ("available" if client["available"] else "missing"),
             "Bundle: " + bundle["status"]]
    if bundle.get("sha"):
        lines.append(f"RRG: {bundle['sha'][:12]} ({bundle['channel']})")
        lines.append("Bundle hashes: " + ("verified" if bundle["files_verified"] else "not checked"))
        if client["available"] and not client["matches_selected_bundle"]:
            lines.append("Client override differs from bundle.")
    if bundle.get("detail"):
        lines.append(bundle["detail"])
    if client.get("detail"):
        lines.append(client["detail"])
    lines.extend((f"USB: {usb['accessible']}/{usb['candidates']} candidates accessible",
                  f"Bluetooth: {radio['status']}"))
    if radio.get("detail"):
        lines.append(radio["detail"])
    lines.extend(("", report["limits"], "Report excludes paths, device IDs, pairing codes and session logs."))
    return "\n".join(lines)


def save_report(path: Path, report: dict) -> None:
    """Save a new private report; never follow a symlink or replace a file."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, sort_keys=True)
        stream.write("\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Print an identifier-free JSON report")
    parser.add_argument("--verify-bundle", action="store_true", help="Verify every local bundle file hash (may take a minute)")
    parser.add_argument("--no-radio", action="store_true", help="Skip even the local Bluetooth controller query")
    parser.add_argument("--output", type=Path, help="Save JSON to a new private file; existing files are never replaced")
    args = parser.parse_args(argv)
    report = collect_diagnostics(args.verify_bundle, not args.no_radio)
    if args.output:
        try:
            save_report(args.output, report)
        except OSError:
            print("Could not create the report. Choose a new filename in an existing writable folder.", file=sys.stderr)
            return 2
    print(json.dumps(report, indent=2, sort_keys=True) if args.json else format_diagnostics(report))
    return 1 if report["bundle"]["status"] == "invalid" or not report["client"]["available"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
