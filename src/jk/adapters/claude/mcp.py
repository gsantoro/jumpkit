"""MCP servers and claude.ai connectors: where Claude Code keeps them, and the allowlist.

Without connectors the session runs with --strict-mcp-config and a generated --mcp-config;
with them, deniedMcpServers over every server jk can see (strict drops all connectors)."""

import json
import sys
from pathlib import Path

from jk import JkError, config, read_json
from jk.adapters.claude import plugins
from jk.profile import Profile

CONNECTOR = "claude.ai "


def _config() -> dict:
    return read_json(Path.home() / ".claude.json")


def _project(config: dict, cwd: Path) -> dict:
    projects = config.get("projects") or {}
    return projects.get(str(cwd)) or projects.get(str(cwd.resolve())) or {}


def sources(config: dict, cwd: Path) -> list[dict]:
    """Every server map Claude Code reads, in lookup order: the project's entry in
    ~/.claude.json, <cwd>/.mcp.json, user servers, installed plugins."""
    found = [
        _project(config, cwd).get("mcpServers"),
        read_json(cwd / ".mcp.json").get("mcpServers"),
        config.get("mcpServers"),
    ]
    for _, _, path in plugins.installed():
        data = read_json(path / ".mcp.json")
        servers = data.get("mcpServers", data)
        # plugin servers point at their own files through this variable
        found.append(json.loads(json.dumps(servers).replace("${CLAUDE_PLUGIN_ROOT}", str(path))))
    return [s for s in found if isinstance(s, dict)]


def server_names(cwd: Path) -> list[str]:
    return sorted({n for s in sources(_config(), cwd) for n in s})


def known_connectors() -> list[str]:
    """Connector names the account has used, without the "claude.ai " prefix."""
    known = _config().get("claudeAiMcpEverConnected") or []
    return [n.removeprefix(CONNECTOR) for n in known if isinstance(n, str)]


def servers(profile: Profile, cwd: Path) -> dict:
    """Resolve the profile's `mcp` names to their config entries, first source wins."""
    names = profile.options.get("mcp") or []
    if not names:
        return {}
    config = _config()
    found = {}
    for name in names:
        entry = next((s[name] for s in sources(config, cwd) if name in s), None)
        if isinstance(entry, dict):
            found[name] = entry
    missing = [n for n in names if n not in found]
    if missing:
        raise JkError(
            f"MCP server(s) not found: {', '.join(missing)} (looked in ~/.claude.json, "
            f"{cwd / '.mcp.json'} and installed plugins)"
        )
    disabled = sorted(set(names) & set(_project(config, cwd).get("disabledMcpServers") or []))
    if disabled:
        print(
            f"jk: warning: {', '.join(disabled)} disabled for {cwd} in ~/.claude.json; "
            "enable with /mcp",
            file=sys.stderr,
        )
    return found


def denied(profile: Profile, cwd: Path) -> list[str]:
    """The servers jk's `claude.denied_mcp` setting names, and with connectors every server
    and connector jk can see, minus the allowed ones."""
    always = list(config.get("claude.denied_mcp"))
    connectors = profile.options.get("connectors") or []
    if not connectors:
        return always
    claude_json = _config()
    known = [n for n in claude_json.get("claudeAiMcpEverConnected") or [] if isinstance(n, str)]
    unknown = [c for c in connectors if CONNECTOR + c not in known]
    if unknown:
        names = ", ".join(n.removeprefix(CONNECTOR) for n in known) or "none"
        raise JkError(f"connector(s) not found: {', '.join(unknown)} (known: {names})")
    every = {n for s in sources(claude_json, cwd) for n in s} | set(known) | set(always)
    allowed = set(profile.options.get("mcp") or []) | {CONNECTOR + c for c in connectors}
    return sorted(every - allowed)
