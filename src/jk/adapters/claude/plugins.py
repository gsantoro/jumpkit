"""Claude Code plugins installed on this machine."""

from pathlib import Path

from jk import read_json


def installed() -> list[tuple[str, str, Path]]:
    """(id, name, install path) for every plugin in ~/.claude/plugins/installed_plugins.json."""
    data = read_json(Path.home() / ".claude/plugins/installed_plugins.json")
    plugins = []
    for plugin_id, installs in (data.get("plugins") or {}).items():
        if isinstance(installs, list) and installs and isinstance(installs[0], dict):
            path = installs[0].get("installPath")
            if path:
                plugins.append((plugin_id, plugin_id.split("@")[0], Path(path)))
    return plugins
