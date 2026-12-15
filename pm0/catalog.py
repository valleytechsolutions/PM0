"""Version-matched command and script catalog from the installed PM3 client.

The upstream ``doc/commands.json`` is a generated artifact and can lag behind
master. PM0 asks the exact client binary it is about to run for ``--fulltext``
and ``--markdown`` instead. Unknown or newly added commands remain visible
even if their help format changes; the interactive console is authoritative.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import argparse
import ast
import json
from pathlib import Path
import re
import subprocess
import sys


_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
_DIVIDER = re.compile(r"(?m)^-{87}\s*$")
_SECTION_DIVIDER = re.compile(r"(?m)^={87}[ \t]*$")
_OFFLINE = re.compile(r"(?mi)^available offline:\s*(yes|no)\s*$")
_PYTHON_PACKAGES = {
    "bitarray": "python3-bitarray",
    "Cryptodome": "python3-pycryptodome",
    "cryptography": "python3-cryptography",
    "matplotlib": "python3-matplotlib",
    "numpy": "python3-numpy",
    "PIL": "python3-pil",
    "pyaudio": "python3-pyaudio",
    "requests": "python3-requests",
}
_BUNDLED_PYTHON_MODULES = {"amiibo": "PyAmiibo 0.2"}
_LIBRARY_ONLY_SCRIPTS = frozenset({
    "_pm0_graphics.py",  # PM0's graph display adapter.
    "pm3.py",  # Generated Python binding imported by runnable scripts.
    "pm3_resources.py",  # Resource lookup imported by recovery scripts.
    "amiibo/__init__.py",
    "amiibo/cli.py",
    "amiibo/crypto.py",
    "amiibo/keys.py",
    "amiibo/ntag.py",
})
_LIBRARY_ONLY_NOTE = "Library only: imported by other scripts; no direct run action."


@dataclass(frozen=True)
class ScriptImport:
    module: str
    usage: str  # startup | guarded | deferred | transitive
    debian_package: str | None = None
    bundled_source: str | None = None


@dataclass(frozen=True)
class CommandEntry:
    path: str
    summary: str
    help_text: str
    kind: str = "command"  # command | script
    available_offline: bool | None = None
    source_file: Path | None = None
    script_imports: tuple[ScriptImport, ...] = ()
    script_audit_error: str | None = None

    @property
    def script_execution(self) -> str | None:
        if self.kind != "script":
            return None
        if self.path in _LIBRARY_ONLY_SCRIPTS:
            return "library_only"
        return "indexed_unverified"

    @property
    def command_line(self) -> str:
        if self.kind == "script":
            return f"script run {self.path}"
        return self.path


@dataclass(frozen=True)
class Catalog:
    entries: tuple[CommandEntry, ...]
    missing_fulltext: tuple[str, ...] = ()

    def get(self, path: str) -> CommandEntry | None:
        return next((entry for entry in self.entries if entry.path == path), None)

    def search(self, query: str, limit: int = 50) -> list[CommandEntry]:
        terms = query.casefold().split()
        if not terms:
            return list(self.entries[:limit])
        ranked: list[tuple[int, CommandEntry]] = []
        for entry in self.entries:
            haystack = f"{entry.path} {entry.summary} {entry.help_text}".casefold()
            if all(term in haystack for term in terms):
                path = entry.path.casefold()
                score = sum(4 if path.startswith(term) else 2 if term in path else 1 for term in terms)
                ranked.append((score, entry))
        ranked.sort(key=lambda pair: (-pair[0], pair[1].path))
        return [entry for _, entry in ranked[:limit]]

    def save(self, destination: Path, source_root: Path) -> None:
        source_root = Path(source_root).resolve()
        data = {
            "format": 1,
            "missing_fulltext": list(self.missing_fulltext),
            "entries": [
                {
                    "path": entry.path,
                    "summary": entry.summary,
                    "help_text": entry.help_text,
                    "kind": entry.kind,
                    "available_offline": entry.available_offline,
                    "source_file": str(entry.source_file.resolve().relative_to(source_root)) if entry.source_file else None,
                    "script_execution": entry.script_execution,
                    "script_imports": [vars(item) for item in entry.script_imports],
                    "script_audit_error": entry.script_audit_error,
                }
                for entry in self.entries
            ],
        }
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")


def load_catalog(path: Path, source_root: Path) -> Catalog:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("format") != 1 or not isinstance(data.get("entries"), list):
        raise ValueError("Unsupported PM0 command catalog")
    root = Path(source_root).resolve()
    entries: list[CommandEntry] = []
    for item in data["entries"]:
        if not isinstance(item, dict):
            raise ValueError("Invalid PM0 command catalog entry")
        relative = item.get("source_file")
        source = None
        if relative:
            source = (root / relative).resolve()
            if source != root and root not in source.parents:
                raise ValueError("Catalog script escapes its source tree")
        imports = tuple(ScriptImport(**dependency) for dependency in item.get("script_imports", ()))
        entries.append(CommandEntry(item["path"], item["summary"], item["help_text"],
                                    item["kind"], item.get("available_offline"), source,
                                    imports, item.get("script_audit_error")))
    return Catalog(tuple(entries), tuple(data.get("missing_fulltext", ())))


def parse_markdown(text: str) -> dict[str, tuple[bool | None, str]]:
    """Parse the same command rows emitted by upstream's ``--markdown``."""
    found: dict[str, tuple[bool | None, str]] = {}
    for line in _ANSI.sub("", text).splitlines():
        if not line.startswith("|"):
            continue
        columns = line.split("|", 3)
        if len(columns) < 4:
            continue
        name = columns[1].strip().strip("`").strip()
        offline = columns[2].strip().upper()
        summary = columns[3].rstrip("|").strip().strip("`").strip()
        if not name or name.lower() == "command" or name.startswith("-") or offline not in ("Y", "N"):
            continue
        found[name] = (offline == "Y", summary)
    return found


def parse_fulltext(text: str) -> dict[str, tuple[bool | None, str]]:
    """Preserve each complete upstream help block, even if option syntax shifts."""
    found: dict[str, tuple[bool | None, str]] = {}
    for block in _DIVIDER.split(_ANSI.sub("", text)):
        # Upstream places a category heading after the last command in each
        # section, before the next dashed command separator. It belongs to
        # neither command and would otherwise pollute that command's help.
        block = _SECTION_DIVIDER.split(block, maxsplit=1)[0]
        lines = block.strip().splitlines()
        if not lines:
            continue
        path = lines[0].strip()
        if not path or len(path) > 128 or path.startswith(("=", "-", "#")):
            continue
        match = _OFFLINE.search(block)
        if match is None:
            continue
        found[path] = (match.group(1).lower() == "yes", block.strip())
    return found


def _caught_import_error(handler: ast.ExceptHandler) -> bool:
    """Recognize a fallback for an optional import in a try body."""
    if handler.type is None:
        return True
    names = (handler.type.elts if isinstance(handler.type, ast.Tuple) else (handler.type,))
    return any(isinstance(name, ast.Name) and name.id in
               {"ImportError", "ModuleNotFoundError", "Exception", "BaseException"} for name in names)


def _import_nodes(tree: ast.AST) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []

    def walk(node: ast.AST, usage: str = "startup") -> None:
        if isinstance(node, ast.Import):
            found.extend((alias.name.split(".", 1)[0], usage) for alias in node.names)
            return
        if isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                found.append((node.module.split(".", 1)[0], usage))
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            for child in ast.iter_child_nodes(node):
                walk(child, "deferred" if usage != "guarded" else usage)
            return
        if isinstance(node, (ast.Try, ast.TryStar)):
            guarded = any(_caught_import_error(handler) for handler in node.handlers)
            for child in node.body:
                walk(child, "guarded" if guarded else usage)
            for child in (*node.handlers, *node.orelse, *node.finalbody):
                walk(child, usage)
            return
        for child in ast.iter_child_nodes(node):
            walk(child, usage)

    walk(tree)
    return found


def _audit_python_imports(path: Path, root: Path) -> tuple[tuple[ScriptImport, ...], str | None]:
    """List direct and bundled-helper imports without executing upstream code.

    The result is a dependency hint, not a claim that the script ran. Dynamic
    imports and external programs are outside this static inspection.
    """
    local = {module.stem: module for module in root.rglob("*.py")}
    modules: dict[str, str] = {}
    rank = {"startup": 0, "guarded": 1, "deferred": 2, "transitive": 3}
    visited: set[Path] = set()
    errors: list[str] = []

    def inspect(current: Path, transitive: bool = False) -> None:
        if current in visited:
            return
        visited.add(current)
        try:
            tree = ast.parse(current.read_text(encoding="utf-8-sig"), filename=str(current))
        except (OSError, UnicodeError, SyntaxError) as exc:
            errors.append(f"{current.relative_to(root)}: {type(exc).__name__}: {exc}")
            return
        for module, usage in _import_nodes(tree):
            if module in local and module != current.stem:
                inspect(local[module], True)
            elif module not in sys.stdlib_module_names and module not in {"_pm3", "__builtin__"}:
                usage = "transitive" if transitive else usage
                if module not in modules or rank[usage] < rank[modules[module]]:
                    modules[module] = usage

    inspect(path)
    imports = tuple(ScriptImport(module, usage, _PYTHON_PACKAGES.get(module),
                                 _BUNDLED_PYTHON_MODULES.get(module))
                    for module, usage in sorted(modules.items(), key=lambda item: item[0].casefold()))
    return imports, "; ".join(errors) or None


def _script_files(source_root: Path) -> list[tuple[Path, Path, Path]]:
    """Enumerate bundled scripts without executing or statically auditing them."""
    source_root = Path(source_root).resolve()
    roots = (
        (source_root / "client" / "luascripts", ".lua"),
        (source_root / "client" / "cmdscripts", ".cmd"),
        (source_root / "client" / "pyscripts", ".py"),
    )
    files: list[tuple[Path, Path, Path]] = []
    for root, suffix in roots:
        if not root.is_dir() or source_root not in root.resolve().parents:
            continue
        for path in sorted(root.rglob("*")):
            if (path.is_symlink() or not path.is_file() or path.suffix.lower() != suffix
                    or source_root not in path.resolve().parents):
                continue
            relative = path.relative_to(root)
            files.append((root, path, relative))
    return files


def discover_scripts(source_root: Path, *, only_names: set[str] | None = None) -> list[CommandEntry]:
    """Index scripts shipped beside this exact upstream client build.

    We preserve each filename and its extension: upstream searches Lua, then
    CMD, then Python for extensionless names, so a command without the
    extension can execute a different script when stems overlap. ``only_names``
    avoids re-auditing scripts already described in a verified cached catalog.
    """
    entries: list[CommandEntry] = []
    for root, path, relative in _script_files(source_root):
        name = relative.as_posix()
        if only_names is not None and name not in only_names:
            continue
        suffix = path.suffix.lower()
        kind = {".lua": "Lua", ".cmd": "command", ".py": "Python"}[suffix]
        imports, audit_error = _audit_python_imports(path, root) if suffix == ".py" else ((), None)
        library_only = name in _LIBRARY_ONLY_SCRIPTS
        details = f"{kind} script: {name}"
        if library_only:
            details += "\n" + _LIBRARY_ONLY_NOTE
        else:
            details += f"\nRun: script run {name}"
            if path.name.startswith("_") or (suffix == ".py" and len(relative.parts) > 1):
                details += "\nThis file may be a library/helper; direct execution is unverified"
        if imports:
            hints = ", ".join(f"{item.module} ({item.usage}"
                              + (f"; bundled {item.bundled_source}" if item.bundled_source else "")
                              + ")" for item in imports)
            details += f"\nThird-party Python imports (static audit): {hints}"
        if audit_error:
            details += f"\nStatic audit error: {audit_error}"
        details += "\nExecution status: indexed, not individually verified"
        entries.append(CommandEntry(name, f"{kind} script ({relative})",
                                    details, "script", None, path, imports, audit_error))
    return entries


def load_reconciled_catalog(path: Path, source_root: Path) -> Catalog:
    """Read a verified bundle's cached catalog with current PM0 display fixes.

    This keeps the exact cached command set and never modifies the bundle. It
    removes old help section headings and adds script files that older PM0
    builders omitted, using a quick directory scan before auditing only the
    missing scripts. A missing cached script signals a broken selected bundle.
    """
    source_root = Path(source_root).resolve()
    cached = load_catalog(path, source_root)
    files = _script_files(source_root)
    names = [relative.as_posix() for _, _, relative in files]
    if len(names) != len(set(names)):
        raise ValueError("Selected bundle has duplicate script paths")
    commands = [replace(entry, help_text=_SECTION_DIVIDER.split(entry.help_text, maxsplit=1)[0].rstrip())
                for entry in cached.entries if entry.kind == "command"]
    scripts = {}
    for entry in (item for item in cached.entries if item.kind == "script"):
        if entry.script_execution == "library_only":
            lines = [line for line in entry.help_text.splitlines()
                     if not line.startswith("Run: script run ")]
            if _LIBRARY_ONLY_NOTE not in lines:
                lines.append(_LIBRARY_ONLY_NOTE)
            entry = replace(entry, help_text="\n".join(lines))
        scripts[entry.path] = entry
    missing_files = scripts.keys() - set(names)
    if missing_files:
        raise ValueError(f"Selected bundle is missing catalog script: {sorted(missing_files)[0]}")
    for entry in discover_scripts(source_root, only_names=set(names) - scripts.keys()):
        scripts[entry.path] = entry
    return Catalog(tuple(commands + [scripts[name] for name in names]), cached.missing_fulltext)


def catalog_from_text(fulltext: str, markdown: str, source_root: Path) -> Catalog:
    rows = parse_markdown(markdown)
    help_blocks = parse_fulltext(fulltext)
    if not rows and not help_blocks:
        raise ValueError("The upstream client returned no commands")
    paths = set(rows) | set(help_blocks)
    commands: list[CommandEntry] = []
    missing: list[str] = []
    for path in sorted(paths):
        row = rows.get(path)
        full = help_blocks.get(path)
        if full is None:
            missing.append(path)
        offline = row[0] if row else full[0] if full else None
        summary = row[1] if row and row[1] else "Upstream command"
        help_text = full[1] if full else f"{path}\n{summary}\nRun `{path} --help` in the console for current help."
        commands.append(CommandEntry(path, summary, help_text, "command", offline))
    commands.extend(discover_scripts(source_root))
    return Catalog(tuple(commands), tuple(missing))


def _help_output(client: Path, flag: str, source_root: Path) -> str:
    result = subprocess.run([str(client), flag], cwd=source_root, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            timeout=120, check=True)
    if len(result.stdout) > 32 * 1024 * 1024:
        raise ValueError(f"{flag} output is unexpectedly large")
    return result.stdout


def build_catalog(client: Path, source_root: Path) -> Catalog:
    """Generate the catalog offline from a chosen upstream client binary."""
    # Resolve both paths before _help_output changes cwd. CI commonly passes
    # `upstream/client/proxmark3` and `upstream` as relative paths; otherwise
    # subprocess looks for `upstream/upstream/client/proxmark3`.
    client, source_root = Path(client).resolve(), Path(source_root).resolve()
    if not client.is_file():
        raise FileNotFoundError(client)
    return catalog_from_text(_help_output(client, "--fulltext", source_root),
                             _help_output(client, "--markdown", source_root), source_root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a version-matched PM0 command catalog")
    parser.add_argument("--client", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    catalog = build_catalog(args.client, args.source)
    catalog.save(args.output, args.source)
    print(f"Indexed {len(catalog.entries)} commands and scripts; {len(catalog.missing_fulltext)} without full help")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
