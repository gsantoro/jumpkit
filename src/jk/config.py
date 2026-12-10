"""jk's own settings, lowest first: config/defaults.yaml, the user's ~/.config/jk/config.yaml
(or $JK_CONFIG), the environment variable a key has, and `jk --config KEY=VALUE`."""

import json
import os
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from jk import JkError

# where jk is installed from: {checkout} in paths (an editable install keeps its checkout)
CHECKOUT = Path(__file__).resolve().parents[2]


def defaults_file() -> Path:
    """The wheel carries config/defaults.yaml inside the package; a checkout keeps it in config/."""
    packaged = Path(__file__).with_name("defaults.yaml")
    return packaged if packaged.is_file() else CHECKOUT / "config" / "defaults.yaml"


# `jk --config KEY=VALUE`, for this run; a session passes them on to `jk switch` in this variable
OVERRIDES_ENV = "JK_CONFIG_OVERRIDES"
_overrides: dict[str, object] = {}


def leaves(data: dict | None = None, prefix: str = "") -> dict[str, object]:
    """Every settable key, dotted, with its default value."""
    data = _read(defaults_file()) if data is None else data
    out: dict[str, object] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            out |= leaves(value, f"{prefix}{key}.")
        else:
            out[f"{prefix}{key}"] = value
    return out


def set_overrides(items: list[str]) -> None:
    """Parse KEY=VALUE pairs against the defaults' keys and types; lists take commas."""
    known = leaves()
    for item in items:
        key, eq, value = item.partition("=")
        if not eq:
            raise JkError(f"--config {item}: use KEY=VALUE")
        if key not in known:
            raise JkError(f"--config {item}: unknown key; keys: {', '.join(known)}")
        default = known[key]
        if isinstance(default, list):
            _overrides[key] = [v for v in value.split(",") if v]
        elif isinstance(default, int):
            try:
                _overrides[key] = int(value)
            except ValueError:
                raise JkError(f"--config {item}: {key} takes a number") from None
        else:
            _overrides[key] = value


def overrides() -> dict[str, object]:
    return {**json.loads(os.environ.get(OVERRIDES_ENV) or "{}"), **_overrides}


def overridden(key: str) -> bool:
    """Whether --config set the key: then it beats the key's environment variable too."""
    return key in overrides()


def user_file() -> Path:
    return Path(os.environ.get("JK_CONFIG") or "~/.config/jk/config.yaml").expanduser()


def _read(path: Path) -> dict:
    try:
        data = YAML(typ="safe", pure=True).load(path.read_text()) or {}
    except YAMLError as e:
        raise JkError(f"{path}: {e}") from e
    if not isinstance(data, dict):
        raise JkError(f"{path}: must be a mapping")
    return data


def _merge(base: dict, over: dict, file: Path, prefix: str = "") -> dict:
    out = dict(base)
    for key, value in over.items():
        name = f"{prefix}{key}"
        if key not in base:
            raise JkError(f"{file}: unknown key '{name}'")
        if isinstance(base[key], dict):
            if not isinstance(value, dict):
                raise JkError(f"{file}: '{name}' must be a mapping")
            out[key] = _merge(base[key], value, file, f"{name}.")
        elif value is not None and type(value) is not type(base[key]):
            raise JkError(f"{file}: '{name}' must be a {type(base[key]).__name__}")
        elif value is not None:
            out[key] = value
    return out


def settings() -> dict:
    """The defaults with the user's file on top. Read on every call: it is small, and the
    tests (and a long session) see a changed file at once."""
    data = _read(defaults_file())
    file = user_file()
    if file.is_file():
        data = _merge(data, _read(file), file)
    for key, value in overrides().items():
        *parents, leaf = key.split(".")
        node = data
        for part in parents:
            node = node[part]
        node[leaf] = value
    return data


def get(key: str):
    value = settings()
    for part in key.split("."):
        value = value[part]
    return value


def path(value: str) -> Path:
    return Path(str(value).replace("{checkout}", str(CHECKOUT))).expanduser().absolute()


def cache_dir() -> Path:
    xdg = os.environ.get("XDG_CACHE_HOME")
    return Path(xdg) / "jk" if xdg and not overridden("cache") else path(get("cache"))
