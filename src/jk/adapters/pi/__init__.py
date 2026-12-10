"""pi: exact skill allowlist, only the profile's prompt and no MCP, all through flags."""

from pathlib import Path
from typing import ClassVar

from jk.adapters.pi import measure, packages
from jk.profile import Profile


class PiAdapter:
    name = "pi"
    binary = "pi"
    schema: ClassVar[dict[str, type]] = {"model": str, "effort": str, "tools": list}
    user_skill_roots = (
        "~/.agents/skills",
        "~/.pi/agent/skills",
    )
    project_skill_roots = (
        ".agents/skills",
        ".pi/skills",
    )
    probe = measure.PROBE
    reset = "/new"
    quit = "/quit"

    def parse_probe(self, stdout: str) -> int:
        return measure.parse(stdout)

    def installed_skills(self):
        return packages.installed_skills()

    def choices(self, cwd: Path) -> list[tuple[str, str, list[str]]]:
        return []  # pi's section has no lists to pick from

    def validate(self, profile: Profile) -> None:
        pass  # nothing in pi's section points outside it

    def command(self, profile: Profile) -> list[str]:
        opts = profile.options
        cmd = ["pi", "--no-skills"]
        for skill in profile.skills:
            cmd += ["--skill", str(skill)]
        cmd += ["--no-context-files", "--no-mcp"]
        if profile.prompt:
            cmd += ["--append-system-prompt", str(profile.prompt)]
        if opts.get("model"):
            cmd += ["--model", opts["model"]]
        if opts.get("effort"):
            cmd += ["--thinking", opts["effort"]]  # pi calls effort "thinking"
        if opts.get("tools") is not None:
            tools = opts["tools"]
            cmd += ["--tools", ",".join(tools)] if tools else ["--no-tools"]
        return cmd
