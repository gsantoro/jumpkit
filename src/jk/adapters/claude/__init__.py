"""Claude Code: exact skill, tool and MCP allowlists, built from the profile alone into a folder under it that its sessions share (session.py).

Claude Code has no "only these skills" flag: a --settings file turns off every other skill,
command and installed plugin by name (settings.py), and the profile's skills are linked
into the session folder and loaded with --add-dir under their own names, plugin skills
through a session plugin of the same name with --plugin-dir (skills.py)."""

import json
import os
import shutil
from pathlib import Path
from typing import ClassVar

from jk.adapters.claude import mcp, measure, skills
from jk.adapters.claude.session import new_build, publish
from jk.adapters.claude.settings import own_settings, settings
from jk.profile import Profile


class ClaudeAdapter:
    name = "claude"
    binary = "claude"
    schema: ClassVar[dict[str, type]] = {
        "model": str,
        "effort": str,
        "tools": list,
        "mcp": list,
        "connectors": list,
        "agents": list,  # plugin:agent subagents; no other plugin agent loads
        "settings": str,  # a plain Claude Code settings file, relative to the profile folder
    }
    user_skill_roots = ("~/.claude/skills",)
    project_skill_roots = (".claude/skills",)
    probe = measure.PROBE
    reset = "/clear"
    quit = "/exit"

    def parse_probe(self, stdout: str) -> int:
        return measure.parse(stdout)

    def installed_skills(self):
        return skills.installed_skills()

    def choices(self, cwd: Path) -> list[tuple[str, str, list[str]]]:
        return [
            ("mcp", "Claude Code MCP servers:", mcp.server_names(cwd)),
            ("connectors", "claude.ai connectors:", mcp.known_connectors()),
        ]

    def validate(self, profile: Profile) -> None:
        cwd = profile.cwd or Path.home()  # as command() builds it
        own_settings(profile)
        mcp.servers(profile, cwd)
        mcp.denied(profile, cwd)
        skills.plugin_agents(profile.options.get("agents") or [])

    def command(self, profile: Profile) -> list[str]:
        # the profile's own folder, never the caller's: every run builds the same files, and a project's own skills and MCP servers just load where the session starts
        cwd = profile.cwd or Path.home()
        opts = profile.options
        servers = mcp.servers(profile, cwd)  # fail before writing anything
        denied = mcp.denied(profile, cwd)
        native = skills.native_names(cwd)
        build = new_build(profile.path)
        try:
            allowed, plugin_dirs = skills.link_skills(
                build, profile.skills, native, opts.get("agents") or []
            )
            (build / "settings.json").write_text(
                json.dumps(settings(profile, native, denied, allowed), indent=2)
            )
            if servers:
                # may hold credentials: owner-only from the first byte
                fd = os.open(build / "mcp.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w") as f:
                    json.dump({"mcpServers": servers}, f, indent=2)
            session = publish(build, profile.overridden)
        except BaseException:
            shutil.rmtree(build, ignore_errors=True)
            raise
        cmd = ["claude", "--add-dir", str(session)]
        for d in plugin_dirs:
            cmd += ["--plugin-dir", str(session / d.relative_to(build))]
        if opts.get("tools") is not None:
            tools = list(opts["tools"])
            if profile.skills and "Skill" not in tools:
                tools.append("Skill")  # without it the profile's skills cannot run
            cmd += ["--tools", ",".join(tools)]
        if servers:
            cmd += ["--mcp-config", str(session / "mcp.json")]
        # --add-dir, --tools and --mcp-config take several values; --settings ends their lists,
        # so a prompt after it is never read as a folder or a file
        cmd += ["--settings", str(session / "settings.json")]
        if not opts.get("connectors"):
            cmd.append("--strict-mcp-config")
        if profile.prompt:
            cmd += ["--append-system-prompt-file", str(profile.prompt)]
        if opts.get("model"):
            cmd += ["--model", opts["model"]]
        if opts.get("effort"):
            cmd += ["--effort", opts["effort"]]
        return cmd
