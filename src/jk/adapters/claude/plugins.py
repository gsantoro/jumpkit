"""Claude Code plugins installed on this machine."""

from pathlib import Path

from jk import read_json


def _installs() -> list[tuple[str, str, Path, dict]]:
    data = read_json(Path.home() / ".claude/plugins/installed_plugins.json")
    found = []
    for plugin_id, installs in (data.get("plugins") or {}).items():
        if isinstance(installs, list) and installs and isinstance(installs[0], dict):
            path = installs[0].get("installPath")
            if path:
                decl = installs[0].get("entryDeclarations")
                found.append((plugin_id, plugin_id.split("@")[0], Path(path), decl or {}))
    return found


def declared(install: Path, decl: dict, kind: str) -> list[Path]:
    """The default <install>/<kind> folder, then the paths the install declares for `kind`
    (a string or a list, relative to the install), as Claude Code does: declared paths add to
    the default. A path that resolves outside the install is ignored."""
    value = decl.get(kind) if isinstance(decl, dict) else None
    entries = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    root = install.resolve()
    paths = [install / kind]
    for entry in entries:
        if isinstance(entry, str):
            path = (install / entry).resolve()
            if path.is_relative_to(root) and path not in paths:
                paths.append(path)
    return paths


def installed() -> list[tuple[str, str, Path]]:
    """(id, name, install path) for every plugin in ~/.claude/plugins/installed_plugins.json."""
    return [(i, n, p) for i, n, p, _ in _installs()]
