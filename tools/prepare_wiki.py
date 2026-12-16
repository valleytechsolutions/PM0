"""Validate and copy repository wiki pages for publication to GitHub Wiki.

This only prepares Markdown files. It never commits, pushes or uses a network.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
from urllib.parse import unquote
from urllib.parse import quote


LINK = re.compile(r"(!?)\[([^\]\n]+)\]\(([^\s)]+)\)")
INLINE_CODE = re.compile(r"(`+).*?\1")


def rewrite_prose(body: str, replacement) -> str:
    """Leave fenced and inline code examples intact when publishing Markdown."""
    result = []
    fence = None
    for line in body.splitlines(keepends=True):
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line.rstrip("\r\n"))
        if fence:
            result.append(line)
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip():
                fence = None
        elif marker:
            fence = marker[1]
            result.append(line)
        else:
            start = 0
            for code in INLINE_CODE.finditer(line):
                result.append(LINK.sub(replacement, line[start:code.start()]))
                result.append(code.group())
                start = code.end()
            result.append(LINK.sub(replacement, line[start:]))
    return "".join(result)


def prepare(source: Path, destination: Path, *, repository_root: Path | None = None,
            source_url: str = "https://github.com/valleytechsolutions/PM0/blob/feature/field-workflows/") -> list[str]:
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if source == destination or source in destination.parents or destination in source.parents:
        raise ValueError("Use a separate publication folder outside the source tree.")
    candidates = list(source.glob("*.md"))
    if any(page.is_symlink() or not page.is_file() for page in candidates):
        raise ValueError("Wiki source pages must be regular files, not symbolic links.")
    pages = {page.name: page.read_text(encoding="utf-8") for page in candidates}
    if "Home.md" not in pages:
        raise ValueError("The wiki needs Home.md.")
    rendered = {}
    for name, body in pages.items():
        def replace(match: re.Match) -> str:
            image, label, target = match.groups()
            if ":" in target or target.startswith(("#", "/")):
                return match.group(0)
            filename, separator, fragment = target.partition("#")
            filename = unquote(filename)
            if image or filename not in pages:
                repo = Path(repository_root).resolve() if repository_root else source.parents[1]
                resolved = (source / filename).resolve()
                if repo not in resolved.parents or not resolved.is_file() or "\\" in filename:
                    raise ValueError(f"{name}: missing or unsupported local link {target}")
                url = source_url
                if image:
                    url = url.replace("https://github.com/", "https://raw.githubusercontent.com/").replace("/blob/", "/", 1)
                return f"{image}[{label}]({url}{quote(resolved.relative_to(repo).as_posix())}{separator}{fragment})"
            return f"[{label}]({quote(filename.removesuffix('.md'))}{separator}{fragment})"
        rendered[name] = rewrite_prose(body, replace)
    # Validate everything before creating or replacing any publication file.
    for name in rendered:
        target = destination / name
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise ValueError("Wiki destinations must be regular files, not symbolic links or directories.")
    destination.mkdir(parents=True, exist_ok=True)
    for name, body in rendered.items():
        (destination / name).write_text(body, encoding="utf-8", newline="\n")
    return sorted(rendered)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1] / "docs/wiki")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        pages = prepare(args.source, args.out)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Wiki preparation failed: {exc}\n")
    print(f"Prepared {len(pages)} wiki pages. Review the destination diff before publishing.")


if __name__ == "__main__":
    main()
