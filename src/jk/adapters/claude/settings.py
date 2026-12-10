"""The one --settings file a session gets: the profile's own Claude settings file, with
jk's allowlist keys on top. Claude takes one --settings (the last one wins), so the two
are merged here."""

import json
from pathlib import Path

from jk import JkError
from jk.adapters.claude import plugins
from jk.profile import Profile


def own_settings(profile: Profile) -> dict:
    """The file `settings` names, relative to the profile folder; {} without one."""
    if not profile.options.get("settings"):
        return {}
    path = (profile.path / Path(profile.options["settings"]).expanduser()).absolute()
    if not path.is_file():
        raise JkError(f"{profile.path / 'profile.yaml'}: settings {path} is not a file")
    try:
        own = json.loads(path.read_text())
    except ValueError as e:
        raise JkError(f"{path}: not valid JSON: {e}") from e
    if not isinstance(own, dict):
        raise JkError(f"{path}: must be a JSON object, like Claude's settings.json")
    return own


def settings(
    profile: Profile, native: dict[str, Path], denied: list[str], allowed: set[str]
) -> dict:
    """`allowed`: the profile's skills under the names Claude Code shows them."""
    own = own_settings(profile)
    overrides = {k: v for k, v in (own.get("skillOverrides") or {}).items() if k in allowed}
    out = {
        **own,
        # the profile may tune its own skills (e.g. "name-only"); every other one is off
        "skillOverrides": overrides | {n: "off" for n in native if n not in allowed},
        "enabledPlugins": {plugin_id: False for plugin_id, _, _ in plugins.installed()},
        "disableBundledSkills": True,
        "syncClaudeAiSkills": False,
        "claudeMdExcludes": ["**/*"],
    }
    if denied:
        mine = [d for d in own.get("deniedMcpServers") or [] if isinstance(d, dict)]
        out["deniedMcpServers"] = mine + [{"serverName": n} for n in denied]
    return out
