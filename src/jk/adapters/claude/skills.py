"""Skills as Claude Code sees them: plugin skills for the catalog, the user's and project's
own skills and commands (which the session turns off), and the profile's skills, linked
under their own names for --add-dir, or into a session plugin of the same name for
--plugin-dir so plugin skills keep their prefix."""

import json
import shutil
from pathlib import Path

from jk import JkError
from jk.adapters.claude import plugins
from jk.skills import Skill, children


def installed_skills() -> list[Skill]:
    """The skills of every installed plugin, origin: the plugin's name: <installPath>/skills
    plus the paths the install declares, each a folder of skills or a skill folder itself."""
    found: list[Skill] = []
    for _, name, path, decl in plugins._installs():
        for root in plugins.declared(path, decl, "skills"):
            for skill in (
                [Skill(root.name, name, root)]
                if (root / "SKILL.md").is_file()
                else children(root, name)
            ):
                if all(skill.path != s.path for s in found):
                    found.append(skill)
    return found


def _names(claude_dir: Path) -> dict[str, Path]:
    """Skill and command names Claude Code would load from one .claude folder."""
    names: dict[str, Path] = {}
    skills = claude_dir / "skills"
    if skills.is_dir():
        names |= {d.name: d for d in skills.iterdir() if (d / "SKILL.md").is_file()}
    commands = claude_dir / "commands"
    if commands.is_dir():
        for f in commands.rglob("*.md"):
            names.setdefault(":".join(f.relative_to(commands).with_suffix("").parts), f)
    return names


def native_names(cwd: Path) -> dict[str, Path]:
    """User skills and commands, plus project ones from cwd and every parent folder."""
    folders = [Path.home() / ".claude"] + [d / ".claude" for d in [cwd, *cwd.parents]]
    names: dict[str, Path] = {}
    for folder in dict.fromkeys(folders):  # home can be a parent of cwd
        for name, path in _names(folder).items():
            names.setdefault(name, path)
    return dict(sorted(names.items()))


def plugin_agents(names: list[str]) -> dict[str, Path]:
    """`plugin:agent` -> <installPath>/agents/<agent>.md or a declared agent file; an unknown name is an error."""
    installs = {name: (path, decl) for _, name, path, decl in plugins._installs()}
    found: dict[str, Path] = {}
    missing = []
    for full in names:
        plugin, _, agent = full.partition(":")
        path, decl = installs.get(plugin, (Path("/nonexistent"), {}))
        files = [
            f
            for root in plugins.declared(path, decl, "agents")
            for f in ([root] if root.suffix == ".md" else [root / f"{agent}.md"])
            if f.stem == agent and f.is_file()
        ]
        if agent and files:
            found[full] = files[0]
        else:
            missing.append(full)
    if missing:
        raise JkError(f"plugin agent(s) not found: {', '.join(missing)} (use plugin:agent)")
    return found


def link_skills(
    session: Path, skills: tuple[Path, ...], native: dict[str, Path], agents: list[str]
) -> tuple[set[str], list[Path]]:
    """Plugin skills and the profile's `plugin:agent`s -> <session>/plugins/<plugin>/skills/
    and agents/, one plugin folder per origin for --plugin-dir, so they keep their
    `plugin:name`; every other skill -> <session>/.claude/skills/<name>, for --add-dir.
    Returns the skill names Claude Code shows and the plugin folders."""
    folder = session / ".claude/skills"
    folder.mkdir(parents=True)
    origin = {s.path.resolve(): s.origin for s in installed_skills()}
    plugin_dirs: dict[str, Path] = {}

    def plugin_dir(plugin: str, kind: str) -> Path:
        if plugin not in plugin_dirs:
            plugin_dirs[plugin] = session / "plugins" / plugin
            (plugin_dirs[plugin] / ".claude-plugin").mkdir(parents=True)
            (plugin_dirs[plugin] / ".claude-plugin/plugin.json").write_text(
                json.dumps({"name": plugin})
            )
        (plugin_dirs[plugin] / kind).mkdir(exist_ok=True)
        return plugin_dirs[plugin] / kind

    seen: dict[str, Path] = {}
    for skill in skills:
        plugin = origin.get(skill.resolve())
        name = f"{plugin}:{skill.name}" if plugin else skill.name
        if name in seen:
            raise JkError(f"two skills named {name}: {seen[name]} and {skill}")
        other = None if plugin else native.get(name)
        if other is not None and other.resolve() != skill.resolve():
            raise JkError(
                f"skill {name} ({skill}) has the same name as {other}, "
                "which Claude Code also loads; name one of them by a different folder"
            )
        seen[name] = skill
        target = folder if plugin is None else plugin_dir(plugin, "skills")
        (target / skill.name).symlink_to(skill)
    for full, f in plugin_agents(agents).items():
        # copied: Claude Code skips agent files that are symlinks
        shutil.copyfile(f, plugin_dir(full.partition(":")[0], "agents") / f.name)
    return set(seen), list(plugin_dirs.values())
