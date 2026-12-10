"""The folder <profile folder>/.jk/ that holds the profile's settings file, MCP file and skill links, which every session of the profile shares. A start rewrites them in place only when the profile changed them; a run with one-run overrides that change them gets a folder of its own, .jk/.run-<pid>/, removed by the next start once that run has ended. .jk/ ignores itself in git, so neither the links nor MCP credentials reach the repository that holds the profile."""

import fcntl
import hashlib
import os
import shutil
import tempfile
from pathlib import Path

GENERATED = ("settings.json", "mcp.json", ".claude", "plugins")  # all a build writes


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def new_build(profile_path: Path) -> Path:
    """An empty, owner-only folder to build the session files in, before publish()."""
    # resolved: Claude Code trusts the real folder, not a link to it
    base = profile_path.resolve() / ".jk"
    base.mkdir(mode=0o700, exist_ok=True)
    (base / ".gitignore").write_text("*\n")
    for old in base.glob(".run-*"):
        pid = old.name.removeprefix(".run-")
        if not (pid.isdigit() and _alive(int(pid))) or int(pid) == os.getpid():
            shutil.rmtree(old, ignore_errors=True)
    return Path(tempfile.mkdtemp(prefix=".build-", dir=base))


def _digest(folder: Path) -> str:
    """What the generated entries of folder hold; skill links are not followed."""
    h = hashlib.sha256()
    for top in GENERATED:
        if not (folder / top).exists():
            continue
        walk = os.walk(folder / top) if (folder / top).is_dir() else [(folder, [], [top])]
        for parent, dirs, files in sorted(walk):
            for name in sorted(dirs + files):
                path = Path(parent) / name
                h.update(str(path.relative_to(folder)).encode() + b"\0")
                if path.is_symlink():
                    h.update(os.readlink(path).encode())
                elif path.is_file():
                    h.update(path.read_bytes())
                h.update(b"\0")
    return h.hexdigest()


def publish(build: Path, overridden: bool) -> Path:
    """The folder the session uses: .jk/ itself, rewritten from build when they differ, or for an overridden run that differs, build as .jk/.run-<pid>/."""
    base = build.parent
    with open(base / ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # two starts at once: one rewrites, one finds it done
        if _digest(build) == _digest(base):
            shutil.rmtree(build)
            return base
        if overridden:
            run = base / f".run-{os.getpid()}"
            build.rename(run)  # new_build removed this pid's earlier one
            return run
        for name in GENERATED:
            old = base / name
            if old.is_dir() and not old.is_symlink():
                shutil.rmtree(old)
            else:
                old.unlink(missing_ok=True)
            if (build / name).exists():
                (build / name).rename(old)
        build.rmdir()
        return base
