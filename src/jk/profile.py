"""Profiles on disk: <root>/<harness>/<provider>/<name>/ with profile.yaml,
an optional AGENTS.md (the prompt), and whatever agent files the yaml points at.

A profile belongs to the agent whose folder holds it, so it can never leak settings into
another agent's session. profile.yaml has the shared keys plus that agent's own keys, which
its adapter declares (`Adapter.schema`) and maps to flags."""

import hashlib
import io
import os
import subprocess
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from jinja2 import StrictUndefined, TemplateError
from jinja2.sandbox import SandboxedEnvironment
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from jk import JkError, config, skills

FILE = "profile.yaml"
# keys every profile has, whatever its agent; `context` and `cost` are written by jk measure
COST = "cost"  # a marker type for _valid: the mapping jk measure writes
COST_KEYS = ("input", "output", "cache_read", "cache_write", "turns_100")
SHARED = {
    "name": str,
    "description": str,
    "cwd": str,
    "single": bool,
    "skills": list,
    "context": dict,
    "cost": COST,
    "variables": object,
}
WANT = {
    str: "a string",
    bool: "true or false",
    list: "a list of strings",
    dict: "a mapping with tokens (an integer)",
    COST: f"a mapping written by jk measure: {', '.join(COST_KEYS)}",
}


class ProfileError(JkError):
    pass


@dataclass(frozen=True)
class Profile:
    """A resolved profile."""

    name: str
    path: Path  # the profile folder
    agent: str = ""
    provider: str = ""
    skills: tuple[Path, ...] = ()
    description: str | None = None
    prompt: Path | None = None
    cwd: Path | None = None
    single: bool = False  # one instance per Herdr workspace: send never starts a second
    options: dict = field(default_factory=dict)  # the agent's own keys, checked against its schema
    overridden: bool = False  # this run changes the profile (cwd, model, options or skills)


def _adapters() -> dict:
    # imported here: the adapters import this module for Profile
    from jk.adapters import ADAPTERS

    return ADAPTERS


def profiles_root() -> Path:
    env = os.environ.get("JK_PROFILES")
    if env and not config.overridden("profiles.root"):
        return Path(env).expanduser()
    return config.path(config.get("profiles.root"))


def yaml_rt() -> YAML:
    """Round-trip YAML: keeps comments and order when jk rewrites a profile."""
    y = YAML()
    y.indent(mapping=2, sequence=4, offset=2)
    y.width = 4096  # never hard-wrap long values such as description
    return y


def _valid(value, typ) -> bool:
    if typ is list:
        return isinstance(value, list) and all(isinstance(v, str) for v in value)
    if typ is dict:  # context
        return (
            isinstance(value, dict)
            and set(value) == {"tokens"}
            and isinstance(value["tokens"], int)
            and not isinstance(value["tokens"], bool)
        )
    if typ is COST:
        num = (int, float)
        return (
            isinstance(value, dict)
            and set(value) == set(COST_KEYS)
            and all(isinstance(value[k], num) and not isinstance(value[k], bool) for k in COST_KEYS)
        )
    return isinstance(value, typ)


def inherited_config(folder: Path, boundary: Path, agent: str | None = None) -> dict:
    """Resolve shared YAML inside one canonical source tree."""

    def resolve(path: Path, seen: set[Path]) -> dict:
        file = path.resolve()
        if not file.is_relative_to(boundary.resolve()):
            raise ProfileError(f"{path}: inheritance escapes {boundary}")
        if file in seen:
            raise ProfileError(f"{file}: inheritance cycle")
        if not file.is_file():
            raise ProfileError(f"missing inherited profile: {path}")
        try:
            data = YAML(typ="safe", pure=True).load(file.read_text()) or {}
        except YAMLError as e:
            raise ProfileError(f"{file}: {e}") from e
        if not isinstance(data, dict):
            raise ProfileError(f"{file}: the file must be a mapping")
        parent = data.pop("extends", None)
        if agent:
            schema = {**SHARED, **_adapters()[agent].schema}
            unknown = sorted(set(data) - set(schema))
            if unknown:
                raise ProfileError(
                    f"{file}: unknown key(s) for a {agent} profile: {', '.join(unknown)}"
                )
            for key, value in data.items():
                if value is None:
                    continue
                valid = (
                    (
                        isinstance(value, dict)
                        and all(
                            isinstance(k, str) and isinstance(v, (str, int, float, bool))
                            for k, v in value.items()
                        )
                    )
                    if key == "variables"
                    else _valid(value, schema[key])
                )
                if not valid:
                    raise ProfileError(
                        f"{file}: '{key}' must be valid variables"
                        if key == "variables"
                        else f"{file}: '{key}' must be {WANT[schema[key]]}"
                    )
        for key in ("cwd", "settings"):
            if isinstance(data.get(key), str) and not Path(data[key]).expanduser().is_absolute():
                data[key] = str((file.parent / data[key]).absolute())
        if isinstance(data.get("skills"), list):
            data["skills"] = [
                str((file.parent / value).absolute())
                if isinstance(value, str)
                and "/" in value
                and not value.startswith("~")
                and not Path(value).is_absolute()
                else value
                for value in data["skills"]
            ]
        if parent is None:
            return data
        if not isinstance(parent, str) or not parent.endswith("profile.yaml"):
            raise ProfileError(f"{file}: extends must name a profile.yaml file")
        base = resolve(file.parent / parent, seen | {file})
        if "variables" in base and "variables" in data:
            if not isinstance(base["variables"], dict) or not isinstance(data["variables"], dict):
                raise ProfileError(f"{file}: variables must be mappings")
            data["variables"] = base["variables"] | data["variables"]
        return base | data

    return resolve(folder / FILE, set())


def _prompt_source(folder: Path, boundary: Path) -> Path | None:
    """The closest prompt wins, following the same checked inheritance tree."""
    file = (folder / FILE).resolve()
    while True:
        for filename in ("AGENTS.md.j2", "AGENTS.md"):
            source = file.parent / filename
            if source.is_file():
                if not source.resolve().is_relative_to(boundary.resolve()):
                    raise ProfileError(f"{source}: prompt escapes {boundary}")
                return source
        data = YAML(typ="safe", pure=True).load(file.read_text()) or {}
        if not data.get("extends"):
            return None
        file = (file.parent / data["extends"]).resolve()
        if not file.is_relative_to(boundary.resolve()):
            raise ProfileError(f"{file}: prompt inheritance escapes {boundary}")


def _render_prompt(source: Path | None, variables: dict) -> Path | None:
    if source is None:
        return None
    if source.suffix != ".j2":
        return source if source.read_text().strip() else None

    class DeclaredOnly(SandboxedEnvironment):
        def is_safe_attribute(self, obj, attr, value):
            return False

        def is_safe_callable(self, obj):
            return False

    try:
        environment = DeclaredOnly(undefined=StrictUndefined, autoescape=False)
        environment.globals.clear()
        text = environment.from_string(source.read_text()).render(**variables)
    except TemplateError as e:
        raise ProfileError(f"{source}: {e}") from e
    if not text.strip():
        return None
    cache = config.cache_dir() / "rendered"
    cache.mkdir(parents=True, exist_ok=True)
    output = cache / (hashlib.sha256((str(source) + text).encode()).hexdigest() + ".md")
    output.write_text(text)
    output.chmod(0o600)
    return output


def _boundary(folder: Path) -> Path:
    source = folder.resolve()
    return next(
        (p for p in source.parents if p.name == "profiles"),
        source.parent.parent if folder.is_symlink() else profiles_root(),
    )


def read_config(folder: Path, agent: str) -> dict:
    """Parse and validate a profile.yaml against the shared keys and `agent`'s schema."""
    file = folder / FILE
    boundary = _boundary(folder)
    data = inherited_config(folder, boundary, agent)
    schema = {**SHARED, **_adapters()[agent].schema}
    unknown = sorted(set(data) - set(schema))
    if unknown:
        raise ProfileError(f"{file}: unknown key(s) for a {agent} profile: {', '.join(unknown)}")
    out = {}
    for key, typ in schema.items():
        value = data.get(key)
        if value is None:
            continue  # absent and empty (`model:`) mean the same
        valid = (
            isinstance(value, dict)
            and all(
                isinstance(k, str) and isinstance(v, (str, int, float, bool))
                for k, v in value.items()
            )
            if key == "variables"
            else _valid(value, typ)
        )
        if not valid:
            raise ProfileError(
                f"{file}: '{key}' must be valid variables"
                if key == "variables"
                else f"{file}: '{key}' must be {WANT[typ]}"
            )
        out[key] = value
    if out.get("name", folder.name) != folder.name:
        raise ProfileError(f"{file}: name '{out['name']}' is not the folder's name '{folder.name}'")
    out.setdefault("skills", [])
    return out


def write_config(folder: Path, data: dict) -> None:
    buf = io.StringIO()
    yaml_rt().dump(data, buf)
    (folder / FILE).write_text(buf.getvalue())


def _exists(path: Path) -> bool:
    return path.is_dir() or path.is_symlink()


@lru_cache(maxsize=1)
def pi_models() -> frozenset[str]:
    """Read the installed CLI catalog once per command, without starting a session."""
    try:
        result = subprocess.run(
            ["pi", "--list-models"], capture_output=True, text=True, check=True, timeout=30
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise ProfileError("cannot read pi model catalog; check `pi --list-models`") from e
    # The CLI exposes a whitespace table, not a JSON catalog option.
    lines = [line.split() for line in result.stdout.splitlines() if line.strip()]
    if (
        not lines
        or lines[0] != ["provider", "model", "context", "max-out", "thinking", "images"]
        or len(lines) < 2
        or any(len(row) != 6 for row in lines[1:])
    ):
        raise ProfileError("invalid pi model catalog; check `pi --list-models`")
    return frozenset(f"{row[0]}/{row[1]}" for row in lines[1:])


def allowed_model(agent: str, provider: str, model: str | None) -> None:
    """Check the chosen billing route before starting an agent."""
    providers = config.get("allowed_models").get(agent, {})
    choices = providers.get(provider)
    if not isinstance(choices, list) or not choices or not all(isinstance(m, str) for m in choices):
        raise ProfileError(f"no allowed models configured for {agent}/{provider}")
    if not model or model not in choices:
        raise ProfileError(f"{agent}/{provider}: model {model!r} is not allowed")
    if agent == "pi":
        if not model.startswith(f"{provider}/"):
            raise ProfileError(f"{agent}/{provider}: model {model!r} uses a different provider")
        if model not in pi_models():
            raise ProfileError(
                f"{agent}/{provider}: model {model!r} is unavailable; check `pi --list-models`"
            )


def selected_provider(agent: str, provider: str | None = None) -> str:
    configured = config.get("default_provider").get(agent)
    selected = provider or os.environ.get("JK_PROVIDER") or configured
    if not selected or selected not in config.get("allowed_models").get(agent, {}):
        raise ProfileError(f"unknown provider {selected!r} for {agent}")
    return selected


def find(name: str, agent: str | None = None, provider: str | None = None) -> tuple[str, str]:
    """Find only the chosen harness/provider; never fall back to another route."""
    agent = agent or os.environ.get("JK_HARNESS") or config.get("default_harness")
    root = profiles_root()
    if agent not in _adapters():
        raise ProfileError(f"no harness {agent}; available: {', '.join(sorted(_adapters()))}")
    provider = selected_provider(agent, provider)
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        raise ProfileError(f"invalid profile name {name!r}")
    folder = root / agent / provider / name
    if not _exists(folder):
        raise ProfileError(f"no {agent}/{provider} profile '{name}' in {root}")
    return agent, name


def load(
    name: str,
    agent: str | None = None,
    provider: str | None = None,
    cwd: str | Path | None = None,
    model: str | None = None,
    options: dict | None = None,
    skills_: list[str] | None = None,
) -> Profile:
    """Load a profile (see find for how `agent` picks it). `cwd`, `model`, `options` (the
    agent's keys) and `skills_` override the profile's for one run; a relative `cwd` here is
    relative to the current directory."""
    overridden = cwd is not None or bool(model or options) or skills_ is not None
    agent, name = find(name, agent, provider)
    provider = selected_provider(agent, provider)
    folder = profiles_root() / agent / provider / name
    if not folder.exists():
        raise ProfileError(f"broken link: {folder} -> {folder.readlink()}")
    conf = read_config(folder, agent)
    options = {k: v for k, v in conf.items() if k not in SHARED} | (options or {})
    if model:
        if "model" not in _adapters()[agent].schema:
            raise ProfileError(f"{agent} takes no model")
        options["model"] = model
    boundary = _boundary(folder)
    prompt = _render_prompt(_prompt_source(folder, boundary), conf.get("variables", {}))
    allowed_model(agent, provider, options.get("model"))
    if cwd is not None:
        cwd = Path(cwd).expanduser().absolute()
        if not cwd.is_dir():
            raise ProfileError(f"cwd {cwd} is not a directory")
    elif conf.get("cwd"):
        # relative to the profile folder, like skill paths
        cwd = (folder / Path(conf["cwd"]).expanduser()).absolute()
        if not cwd.is_dir():
            raise ProfileError(f"{folder / FILE}: cwd {cwd} is not a directory")
    return Profile(
        name=name,
        path=folder.absolute(),
        agent=agent,
        provider=provider,
        skills=skills.resolve(
            conf["skills"] if skills_ is None else skills_, folder, cwd or Path.cwd()
        ),
        description=conf.get("description"),
        prompt=prompt.absolute() if prompt else None,
        cwd=cwd,
        single=bool(conf.get("single")),
        options=options,
        overridden=overridden,
    )


@dataclass
class Entry:
    """One row of `jk ls`: read from profile.yaml only, nothing resolved."""

    name: str
    agent: str
    path: Path
    provider: str = ""
    skills: int = 0
    skill_names: tuple[str, ...] = ()  # for jk ls -vvv
    description: str | None = None
    context: dict | None = None  # {tokens}, from jk measure
    cost: dict | None = None  # COST_KEYS, from jk measure
    model: str | None = None
    single: bool = False
    cwd: Path | None = None  # pinned: jk send -C is refused
    link: Path | None = None  # symlink target, when the entry is a link
    error: str | None = None

    @property
    def label(self) -> str:
        """How messages name a resolved harness/provider/profile."""
        return f"{self.agent}/{self.provider} {self.name}"


def list_profiles() -> list[Entry]:
    """Every profile under <root>/<agent>/, folders and links alike, by agent then name.
    A broken link, a bad profile.yaml, or a profile outside an agent folder is listed with
    its error."""
    adapters, root = _adapters(), profiles_root()
    if not root.is_dir():
        return []
    rows = []
    for stray in sorted(root.iterdir()):
        if stray.name not in adapters and (stray.is_symlink() or (stray / FILE).is_file()):
            rows.append(
                Entry(
                    stray.name,
                    "?",
                    stray,
                    error=f"not in an agent folder: move it "
                    f"to {root}/<{'|'.join(adapters)}>/{stray.name}",
                )
            )
    for agent in adapters:
        base = root / agent
        for provider in sorted(base.iterdir()) if base.is_dir() else []:
            if not provider.is_dir():
                continue
            for entry in sorted(provider.iterdir()):
                link = entry.readlink() if entry.is_symlink() else None
                if link is None and not (entry / FILE).is_file():
                    continue
                row = Entry(entry.name, agent, entry, provider=provider.name, link=link)
                try:
                    if not entry.exists():
                        raise ProfileError(f"broken link: {entry} -> {link}")
                    conf = read_config(entry, agent)
                    allowed_model(agent, provider.name, conf.get("model"))
                except ProfileError as e:
                    row.error = str(e)
                else:
                    row.skills = len(conf["skills"])
                    row.skill_names = tuple(str(x) for x in conf["skills"])
                    row.description = conf.get("description")
                    row.context = conf.get("context")
                    row.cost = conf.get("cost")
                    row.model = conf.get("model")
                    row.single = bool(conf.get("single"))
                    if conf.get("cwd"):
                        row.cwd = (entry / Path(conf["cwd"]).expanduser()).absolute()
                rows.append(row)
    return rows
