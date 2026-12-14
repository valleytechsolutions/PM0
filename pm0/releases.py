"""Resolve immutable upstream source revisions for PM0 update channels."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any, Callable
from urllib.parse import quote
from urllib.request import Request, urlopen


API = "https://api.github.com/repos/RfidResearchGroup/proxmark3"
SOURCE_REPO = "https://github.com/RfidResearchGroup/proxmark3"
CHANNELS = ("master", "stable", "prerelease")
_SHA = re.compile(r"[0-9a-f]{40}\Z")


class ReleaseUnavailable(RuntimeError):
    """The selected upstream channel has no published revision."""


@dataclass(frozen=True)
class SourceRef:
    channel: str
    sha: str
    ref: str
    label: str
    published_at: str | None = None


def _fetch_json(url: str) -> Any:
    request = Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "PM0-Updater",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def _sha(value: Any) -> str:
    if not isinstance(value, str) or not _SHA.fullmatch(value.lower()):
        raise ReleaseUnavailable("Upstream did not return a valid commit SHA")
    return value.lower()


def resolve(channel: str = "master", *, fetch_json: Callable[[str], Any] = _fetch_json) -> SourceRef:
    """Resolve master or the latest published release to its exact Git commit.

    A release tag's target_commitish is not itself a pinned revision, so the
    commit endpoint resolves both lightweight and annotated tags.
    """
    if channel not in CHANNELS:
        raise ValueError(f"Unknown channel {channel!r}; choose master, stable, or prerelease")
    if channel == "master":
        data = fetch_json(f"{API}/commits/master")
        return SourceRef(channel, _sha(data.get("sha")), "master", "Development master",
                         data.get("commit", {}).get("committer", {}).get("date"))

    releases = fetch_json(f"{API}/releases?per_page=100")
    if not isinstance(releases, list):
        raise ReleaseUnavailable("Could not read upstream releases")
    wanted_prerelease = channel == "prerelease"
    candidates = [item for item in releases
                  if isinstance(item, dict) and not item.get("draft")
                  and bool(item.get("prerelease")) == wanted_prerelease
                  and isinstance(item.get("tag_name"), str)]
    # The API's list order is not a stable promise about publication time.
    match = max(candidates, key=lambda item: (item.get("published_at") or item.get("created_at") or "")) if candidates else None
    if match is None:
        raise ReleaseUnavailable("No upstream prerelease is published" if wanted_prerelease
                                 else "No upstream stable release is published")
    tag = match["tag_name"]
    commit = fetch_json(f"{API}/commits/{quote(tag, safe='')}")
    return SourceRef(channel, _sha(commit.get("sha")), tag,
                     match.get("name") or tag, match.get("published_at"))
