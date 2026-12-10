"""pi packages: the skills pi installs from git or local sources in ~/.pi/agent/settings.json."""

from pathlib import Path

from jk import read_json
from jk.skills import Skill, walk


def packages() -> list[tuple[str, Path]]:
    """(name, folder) for every package in pi's settings; name is the source's last segment."""
    home = Path.home()
    found = []
    for pkg in read_json(home / ".pi/agent/settings.json").get("packages") or []:
        source = pkg.get("source") if isinstance(pkg, dict) else pkg
        if not isinstance(source, str) or not source:
            continue
        if source.startswith("git:"):
            folder = home / ".pi/agent/git" / source.removeprefix("git:")
        elif source.startswith(("npm:", "http:", "https:")):
            continue  # shortcut: npm/url packages not mapped; name their skills by path
        else:
            folder = Path(source).expanduser()
        found.append((folder.name, folder))
    return found


def skill_roots(folder: Path) -> list[Path]:
    """Where a package keeps its skills, as pi reads it: package.json's `pi.skills` (paths or
    globs; `!` exclusions are ignored, so jk may see more than pi loads), else `skills/`,
    else the whole package."""
    manifest = read_json(folder / "package.json").get("pi")
    entries = manifest.get("skills") if isinstance(manifest, dict) else None
    if isinstance(entries, list):
        roots: list[Path] = []
        for entry in entries:
            if isinstance(entry, str) and not entry.startswith("!"):
                rel = entry.removeprefix("./")
                roots += (
                    sorted(folder.glob(rel)) if any(c in rel for c in "*?[") else [folder / rel]
                )
        return roots
    return [folder / "skills"] if (folder / "skills").is_dir() else [folder]


def installed_skills() -> list[Skill]:
    """Every skill in every package, origin: the package's name."""
    found: list[Skill] = []
    for name, folder in packages():
        for root in skill_roots(folder):
            found += walk(root, name)
    return found
