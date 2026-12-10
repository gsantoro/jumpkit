"""The skill catalog: every installed skill jk can name, for any agent.

Each adapter says where its agent keeps skills: user and project folders, and the skills
it installs its own way (plugins, packages). The catalog searches them in registry order."""

import os
from dataclasses import dataclass
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from jk import JkError, config

SKIP = {".git", "node_modules", ".venv"}


class SkillError(JkError):
    pass


@dataclass(frozen=True)
class Skill:
    name: str
    origin: str  # "user", "project", or the plugin or package an adapter found it in
    path: Path


def description(skill: Path) -> str:
    """The `description` in a skill's SKILL.md frontmatter, on one line; "" if it has none."""
    try:
        text = (skill / "SKILL.md").read_text()
        _, front, _ = text.split("---", 2) if text.startswith("---") else ("", "", "")
        data = YAML(typ="safe", pure=True).load(front)
    except (OSError, ValueError, YAMLError):  # a listing: an unreadable skill shows nothing
        return ""
    value = data.get("description") if isinstance(data, dict) else None
    return " ".join(str(value).split()) if value else ""


def _adapters():
    # imported here: the adapters import this module for Skill
    from jk.adapters import ADAPTERS

    return ADAPTERS.values()


def user_roots() -> list[Path]:
    """User skill folders: $JK_SKILL_ROOTS, else config skills.roots, else every agent's own
    in registry order."""
    env = os.environ.get("JK_SKILL_ROOTS")
    use_env = env and not config.overridden("skills.roots")
    roots = [r for r in env.split(":") if r] if use_env else config.get("skills.roots")
    roots = roots or [r for a in _adapters() for r in a.user_skill_roots]
    return list(dict.fromkeys(Path(r).expanduser().absolute() for r in roots))


def project_roots(cwd: Path) -> list[Path]:
    return list(dict.fromkeys(cwd / r for a in _adapters() for r in a.project_skill_roots))


def children(root: Path, origin: str) -> list[Skill]:
    """Skills directly inside root: <root>/<name>/SKILL.md."""
    try:
        return [
            Skill(d.name, origin, d) for d in sorted(root.iterdir()) if (d / "SKILL.md").is_file()
        ]
    except OSError:
        return []


def walk(root: Path, origin: str) -> list[Skill]:
    """Every folder holding SKILL.md under root (root itself included), skipping SKIP."""
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP)
        if "SKILL.md" in filenames:
            found.append(Skill(Path(dirpath).name, origin, Path(dirpath)))
    return found


def catalog(cwd: Path) -> list[Skill]:
    """All skills, in resolution order: user folders, project folders, then what each agent
    installed its own way."""
    skills: list[Skill] = []
    for root in user_roots():
        skills += children(root, "user")
    for root in project_roots(cwd):
        skills += children(root, "project")
    for adapter in _adapters():
        skills += adapter.installed_skills()
    return skills


def resolve(entries: list[str], base: Path, cwd: Path) -> tuple[Path, ...]:
    """Skill entries -> absolute skill folders, in order, deduped. Paths are relative to base."""
    skills: list[Skill] | None = None  # built on first name lookup
    found: list[Path] = []
    missing: list[str] = []
    for entry in entries:
        if "/" in entry or entry.startswith("~"):
            path = (base / Path(entry).expanduser()).absolute()
            hit = path if (path / "SKILL.md").is_file() else None
        else:
            if skills is None:
                skills = catalog(cwd)
            origin, _, name = entry.rpartition(":")
            hit = next(
                (s.path for s in skills if s.name == name and (not origin or s.origin == origin)),
                None,
            )
        if hit is None:
            missing.append(entry)
        elif hit not in found:
            found.append(hit)
    if missing:
        raise SkillError(f"skill(s) not found: {', '.join(missing)} (see `jk skills`)")
    return tuple(found)
