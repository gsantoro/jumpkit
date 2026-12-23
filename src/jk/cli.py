"""jk: start an agent with a profile, and manage profiles."""

import inspect
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Annotated

import questionary
import questionary.prompts.common
import typer

# typer bundles click privately: these two are the only reasons to reach into it
from typer._click.exceptions import UsageError
from typer._click.shell_completion import CompletionItem
from typer._completion_shared import get_completion_script
from typer.completion import completion_init

from jk import JkError, config, herdr, prices
from jk.adapters import ADAPTERS, get_adapter
from jk.measure import measure_all
from jk.profile import (
    FILE,
    Profile,
    find,
    list_profiles,
    load,
    profiles_root,
    selected_provider,
    write_config,
)
from jk.skills import catalog, description, resolve

# checkboxes as [x] and [ ]: questionary has no option for it, its renderer reads these names
questionary.prompts.common.INDICATOR_SELECTED = "[x]"
questionary.prompts.common.INDICATOR_UNSELECTED = "[ ]"


def _suggested_models(agent: str) -> list[tuple[str, str]]:
    """(model, role) from jk's models.<agent> setting: "<model> <role>" each."""
    return [
        (e.partition(" ")[0], e.partition(" ")[2].strip()) for e in config.get(f"models.{agent}")
    ]


def _columns(rows: list[list[str]], right: tuple[int, ...] = (), indent: int = 0) -> list[str]:
    """Rows of cells as aligned lines, header first; `right` columns are right-aligned. The
    last column is cut to the terminal's width (minus `indent`) so each row stays one line."""
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]) - 1)]
    room = max(20, shutil.get_terminal_size().columns - indent - sum(widths) - 2 * len(widths))
    lines = []
    for r in rows:
        cells = [
            c.rjust(w) if i in right else c.ljust(w) for i, (c, w) in enumerate(zip(r, widths))
        ]
        last = r[-1] if len(r[-1]) <= room else r[-1][: room - 1] + "…"
        lines.append("  ".join([*cells, last]).rstrip())
    return lines


def _model_choices(agent: str, provider: str | None = None) -> list:
    """Only approved suggestions for the chosen route; a custom list needs no prices."""
    suggestions = [
        (m, r)
        for m, r in _suggested_models(agent)
        if provider is None or m in config.get("allowed_models")[agent][provider]
    ]
    if not suggestions:
        return []
    catalogue = prices.catalogue()
    rows, models = [["MODEL", "$/1M IN", "OUT", "CACHED", "ROLE"]], []
    for model, role in suggestions:
        r = prices.rates(model, catalogue)
        cost = [f"${r[k] * 1e6:.2f}" for k in ("input", "output", "read")] if r else ["-"] * 3
        rows.append([model, *cost, role])  # role last: the column cut to fit
        models.append(model)
    header, *lines = _columns(rows, right=(1, 2, 3), indent=3)
    return [questionary.Separator(header)] + [
        questionary.Choice(line, value=m) for line, m in zip(lines, models, strict=True)
    ]


def launch_options() -> set[str]:
    """The options of `run`, which also start a session when they come first:
    `jk -p NAME …` means the hidden `jk run -p NAME …`."""
    names = set()
    for param in inspect.signature(run).parameters.values():
        for meta in getattr(param.annotation, "__metadata__", ()):
            if isinstance(meta, typer.models.OptionInfo):
                # in Annotated form the first name lands in `default`, the rest in param_decls
                first = [meta.default] if isinstance(meta.default, str) else []
                names.update(n for n in [*first, *meta.param_decls] if n.startswith("-"))
    return names


# ---------------------------------------------------------------- completion


def complete_profiles(ctx: typer.Context, incomplete: str) -> list[tuple[str, str]]:
    """Names in the selected harness/provider only."""
    agent = ctx.params.get("agent") or config.get("default_harness")
    agent = agent[0] if isinstance(agent, list) and agent else agent
    provider = ctx.params.get("provider") or selected_provider(agent)
    return [
        (e.name, f"{e.agent}/{e.provider}")
        for e in list_profiles()
        if e.name.startswith(incomplete) and e.agent == agent and e.provider == provider
    ]


def complete_config(incomplete: str) -> list[tuple[str, str]]:
    """jk's settings as KEY=, with the default as help."""
    return [
        (f"{k}=", f"default: {v}") for k, v in config.leaves().items() if k.startswith(incomplete)
    ]


def complete_sets(ctx: typer.Context, incomplete: str) -> list[tuple[str, str]]:
    """KEY= for keys of the selected harness, or all harnesses."""
    agent = ctx.params.get("agent")
    owners = [agent] if agent in ADAPTERS else list(ADAPTERS)
    keys: dict[str, list[str]] = {}
    for a in owners:
        for k in ADAPTERS[a].schema:
            keys.setdefault(f"{k}=", []).append(a)
    if ctx.command.name in ("run", "switch"):
        keys.setdefault("skills=", []).append("every agent")
    return [(k, ", ".join(v)) for k, v in keys.items() if k.startswith(incomplete)]


def complete_shells(incomplete: str) -> list[str]:
    return [s for s in config.get("completion") if s.startswith(incomplete)]


def complete_agents(incomplete: str) -> list[str]:
    return [a for a in sorted(ADAPTERS) if a.startswith(incomplete)]


def complete_providers(ctx: typer.Context, incomplete: str) -> list[str]:
    harness = ctx.params.get("agent") or config.get("default_harness")
    if isinstance(harness, list):
        harness = harness[0] if len(harness) == 1 else config.get("default_harness")
    return [p for p in config.get("allowed_models").get(harness, {}) if p.startswith(incomplete)]


def complete_skills(incomplete: str) -> list[tuple[str, str]]:
    seen = {}
    for s in catalog(Path.cwd()):
        if s.name.startswith(incomplete):
            seen.setdefault(s.name, s.origin)
    return list(seen.items())


class Group(typer.core.TyperGroup):
    """Bare `jk` lists profiles, `jk -H HARNESS` filters them, `jk -p PROFILE …` means
    `jk run -p PROFILE …`; every other first word is a command."""

    def parse_args(self, ctx, args):
        i = 0  # skip jk's own options (--config KEY=VALUE) to the first real word
        while i < len(args) and args[i].split("=")[0] == "--config":
            i += 1 if "=" in args[i] else 2
        head, rest = args[:i], args[i:]
        if not rest:
            if not ctx.resilient_parsing:  # `jk <TAB>` still completes the commands
                rest = ["ls"]
        elif rest[0].split("=")[0] in launch_options():
            # Harness and provider alone filter the list; other options start a session.
            words = {a.split("=")[0] for a in rest if a.startswith("-")} & launch_options()
            rest = ["ls" if words <= {"-H", "--harness", "--provider"} else "run", *rest]
        return super().parse_args(ctx, [*head, *rest])

    def resolve_command(self, ctx, args):
        try:
            return super().resolve_command(ctx, args)
        except UsageError as e:
            if args and any(
                (profiles_root() / a / p / args[0]).exists()
                for a in ADAPTERS
                for p in config.get("allowed_models").get(a, {})
            ):
                e.message = f"{e.message.rstrip('.')}. To start that profile: jk -p {args[0]}"
            raise

    def shell_complete(self, ctx, incomplete):
        items = super().shell_complete(ctx, incomplete)
        if incomplete.startswith("-"):  # offer the session options at the top level too
            items += [
                CompletionItem(o) for o in sorted(launch_options()) if o.startswith(incomplete)
            ]
        return items


# add_completion=False skips this, and without it the _JK_COMPLETE requests find no shell
completion_init()

app = typer.Typer(
    cls=Group,
    add_completion=False,  # `jk install completion` instead: it never edits rc files
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
    help="Start pi or Claude Code with a profile: its prompt, exact skills, tools and MCP "
    "servers.\n\n"
    "List profiles: jk [--harness HARNESS] [--provider PROVIDER]\n\n"
    "Start a session: jk [-H HARNESS] [--provider PROVIDER] -p PROFILE [-m MODEL] [-C DIR] [--set KEY=VALUE]… [--dry-run] "
    "[-- AGENT ARGS]\n\n"
    "Without selection, use default_harness and default_provider.<harness> from config.",
)


@app.callback()
def jk_options(
    overrides: Annotated[
        list[str] | None,
        typer.Option(
            "--config",
            help="KEY=VALUE for one of jk's settings, this run only (see config/defaults.yaml); "
            "repeatable, lists take commas.",
            autocompletion=complete_config,
        ),
    ] = None,
) -> None:
    config.set_overrides(overrides or [])


ProfileArg = Annotated[str, typer.Argument(help="Profile name.", autocompletion=complete_profiles)]
ProfileOpt = Annotated[
    str,
    typer.Option("--profile", "-p", help="Profile name.", autocompletion=complete_profiles),
]
HarnessOpt = Annotated[
    str | None,
    typer.Option(
        "--harness", "-H", help="Agent harness (pi or claude).", autocompletion=complete_agents
    ),
]
ProviderOpt = Annotated[
    str | None,
    typer.Option(
        "--provider",
        help="Model provider; default from jk config.",
        autocompletion=complete_providers,
    ),
]
ModelOpt = Annotated[
    str | None, typer.Option("--model", "-m", help="Model instead of the profile's, this run only.")
]
CwdOpt = Annotated[
    str | None,
    typer.Option("--cwd", "-C", help="Directory instead of the profile's, this run only."),
]
SetOpt = Annotated[
    list[str] | None,
    typer.Option(
        "--set",
        help="KEY=VALUE for any of the agent's profile keys, or skills, this run only; "
        "repeatable, lists take commas.",
        autocompletion=complete_sets,
    ),
]


# ---------------------------------------------------------------- run / switch


def _parse_sets(items: list[str], agent: str, extra: dict | None = None) -> dict:
    """--set KEY=VALUE, checked against the agent's schema (plus `extra` keys); list keys
    collect repeated and comma-separated values."""
    schema = {**get_adapter(agent).schema, **(extra or {})}
    options: dict = {}
    for item in items:
        key, eq, value = item.partition("=")
        if not eq:
            raise JkError(f"--set {item}: use KEY=VALUE")
        if key not in schema:
            raise JkError(
                f"--set {item}: a {agent} profile has no {key}; keys: {', '.join(schema)}"
            )
        if schema[key] is list:
            options.setdefault(key, []).extend(v for v in value.split(",") if v)
        else:
            options[key] = value
    return options


def build(
    name: str,
    agent: str | None = None,
    provider: str | None = None,
    extra=(),
    model: str | None = None,
    cwd: str | None = None,
    sets: list[str] | None = None,
) -> tuple[Profile, list[str]]:
    """The profile with this run's overrides, and the command that starts it."""
    owner, name = find(name, agent, provider)
    options = _parse_sets(sets or [], owner, extra={"skills": list})
    skills_ = options.pop("skills", None)
    if any(
        a in ("--model", "-m", "--provider", "--api-key")
        or a.startswith(("--model=", "--provider=", "--api-key=", "-m="))
        or (a.startswith("-m") and not a.startswith("--"))
        for a in extra
    ):
        raise JkError("model/provider overrides after -- bypass jk's allowlist; use -m instead")
    profile = load(
        name, agent=owner, provider=provider, cwd=cwd, model=model, options=options, skills_=skills_
    )
    return profile, get_adapter(profile.agent).command(profile) + list(extra)


def _noop(signum, frame):
    """jk ignores Ctrl-C while the agent runs; a handler (unlike SIG_IGN) resets on exec,
    so the agent still gets the default."""


def _interactive() -> bool:
    """Is there a terminal for the session to own? An agent's Bash tool has none."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def _session_dir() -> Path:
    return config.cache_dir() / "sessions" / str(os.getpid())


def _register_in_herdr(request: dict) -> None:
    """In a Herdr pane, name this session's agent in the background, as `jk send` would."""
    pane = os.environ.get("HERDR_PANE_ID")
    if os.environ.get("HERDR_ENV") != "1" or not pane or os.environ.get(NO_REGISTER):
        return
    name = request["name"]
    if not PROFILE_NAME.fullmatch(_identity_of(name)):
        return
    agent = request.get("agent") or os.environ.get("JK_HARNESS") or ""
    try:
        agent = load(name, agent=request.get("agent"), provider=request.get("provider")).agent
    except JkError:
        return  # build reports it right after
    threading.Thread(target=_register, args=(name, agent, pane), daemon=True).start()


def launch(request: dict, extra: list[str]) -> int:
    """Run the agent as a child; when `jk switch` asked for another profile, start that one."""
    session_env = config.get("session_env")
    if os.environ.get(session_env):
        raise JkError("already inside a jk session; use `jk switch -p PROFILE`")
    # A session owns its terminal. Without a TTY — an agent's Bash tool, which in Herdr must
    # use `jk send` — Popen blocks there until the caller cancels it. A human's pane has one.
    if os.environ.get("HERDR_ENV") == "1" and not _interactive():
        raise JkError(
            f"no terminal on stdin/stdout, so {request['name']} would block: in a Herdr pane"
            f' hand the work on with `jk send -p {request["name"]} "<brief>"` (`--wait` for the reply)'
        )
    _register_in_herdr(request)
    session = _session_dir()
    session.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, session_env: str(session)}
    if config.overrides():
        env[config.OVERRIDES_ENV] = json.dumps(config.overrides())
    previous = {s: signal.signal(s, _noop) for s in (signal.SIGINT, signal.SIGTERM)}
    try:
        while True:
            profile, cmd = build(**request, extra=extra)
            if shutil.which(cmd[0]) is None:
                raise JkError(f"{cmd[0]} not found on PATH")
            # like `cd`: the agent's shells and status line read $PWD, not the process's folder
            run_env = {**env, "PWD": str(profile.cwd)} if profile.cwd else env
            run_env = {
                **run_env,
                "JK_PROFILE": profile.name,
                "JK_HARNESS": profile.agent,
                "JK_PROVIDER": profile.provider,
            }  # for status lines; set per run, so it follows `jk switch`
            proc = subprocess.Popen(cmd, cwd=profile.cwd, env=run_env)
            (session / "agent.pid").write_text(str(proc.pid))
            code = proc.wait()
            nxt = session / "next"
            if not nxt.exists():
                return code
            request, extra = json.loads(nxt.read_text()), []
            nxt.unlink()
            # an agent ended by a signal may leave the terminal in raw mode
            subprocess.run(["stty", "sane"], stderr=subprocess.DEVNULL, check=False)
    finally:
        for s, handler in previous.items():
            signal.signal(s, handler)
        shutil.rmtree(session, ignore_errors=True)


@app.command(hidden=True)
def run(
    profile: ProfileOpt,
    extra: Annotated[
        list[str] | None, typer.Argument(help="After --: passed to the agent, last.")
    ] = None,
    agent: HarnessOpt = None,
    provider: ProviderOpt = None,
    model: ModelOpt = None,
    cwd: CwdOpt = None,
    sets: SetOpt = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print the command, start nothing.")
    ] = False,
    force: Annotated[
        bool,
        typer.Option(
            "--force", help="Start a single-instance profile even if the workspace has one."
        ),
    ] = False,
) -> int:
    """Start the profile's agent in this terminal: `jk -p PROFILE`."""
    request = {
        "name": profile,
        "agent": agent,
        "provider": provider,
        "model": model,
        "cwd": cwd,
        "sets": sets,
    }
    if os.environ.get("HERDR_ENV") == "1" and not dry_run:
        prof = load(profile, agent=agent, provider=provider)
        if prof.single:
            _refuse_second(prof.name, prof.agent, None, force)
    if dry_run:
        prof, cmd = build(**request, extra=extra or [])
        cd = f"cd {shlex.quote(str(prof.cwd))} && " if prof.cwd else ""
        print(
            f"jk: {prof.agent}/{prof.provider}/{prof.name} model={prof.options.get('model')}",
            file=sys.stderr,
        )
        print(cd + shlex.join(cmd))
        return 0
    return launch(request, extra or [])


@app.command()
def switch(
    profile: ProfileOpt,
    agent: HarnessOpt = None,
    provider: ProviderOpt = None,
    model: ModelOpt = None,
    cwd: CwdOpt = None,
    sets: SetOpt = None,
):
    """From inside a jk session: end the agent and start PROFILE in the same terminal."""
    session = os.environ.get(config.get("session_env"))
    if not session:
        raise JkError("not inside a jk session; start one with `jk -p PROFILE`")
    if cwd:
        cwd = str(Path(cwd).expanduser().absolute())  # the parent jk runs elsewhere
    agent = agent or os.environ.get("JK_HARNESS")
    provider = provider or os.environ.get("JK_PROVIDER")
    request = {
        "name": profile,
        "agent": agent,
        "provider": provider,
        "model": model,
        "cwd": cwd,
        "sets": sets,
    }
    build(**request)  # fail here, with the agent still running
    folder = Path(session)
    (folder / "next").write_text(json.dumps(request))
    print(f"jk: ending this agent; {profile} starts next", file=sys.stderr)
    os.kill(int((folder / "agent.pid").read_text()), signal.SIGTERM)


# ---------------------------------------------------------------- send
# jk talks to Herdr only through the herdr CLI, the way its skill (`herdr --skill`) says:
# check HERDR_ENV first, read every id from the JSON a command returns, open workspaces with
# --no-focus, give each instance a tab of its own, prompt an agent only once Herdr reports it
# idle or done, and never close what jk did not open.

NAME_MAX = 29  # the longest profile name jk takes
PROFILE_PART = 20  # Herdr names stop at 32 characters: the rest is for "<pane>-"
PROFILE_NAME = re.compile(rf"[a-z][a-z0-9_-]{{0,{NAME_MAX - 1}}}")
READY = ("idle", "done")
NO_REGISTER = "JK_NO_REGISTER"  # set in panes `jk send` starts: it names their agent itself
REPLY_FOOTER = """

---
When you finish, or stop because you need the user, report back in at most three lines:

    jk reply --to {pane} "<report>"
"""


def _need_herdr(command: str) -> None:
    if os.environ.get("HERDR_ENV") != "1":
        raise JkError(f"jk {command} needs a Herdr pane (HERDR_ENV=1)")


def _text(arg: str, what: str) -> str:
    """The argument, or stdin for `-`; never empty."""
    text = sys.stdin.read() if arg == "-" else arg
    if not text.strip():
        raise JkError(f"the {what} is empty")
    return text


def _brief_file(stem: str, text: str) -> Path:
    """A new file under <cache>/briefs/ holding text: briefs, and the reports that answer them."""
    folder = config.cache_dir() / "briefs"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{stem}-{datetime.now(UTC):%Y%m%dT%H%M%S%fZ}.md"
    path.write_text(text)
    return path


def _wait_for(pane: str, ready) -> dict:
    """Poll the pane's agent until ready(agent) is true; fail after send.start_timeout."""
    timeout = config.get("send.start_timeout")
    deadline = time.monotonic() + timeout
    while True:
        seen = herdr.agent(pane)
        if seen and ready(seen):
            return seen
        if time.monotonic() >= deadline:
            raise JkError(f"no ready agent in pane {pane} after {timeout}s; nothing sent")
        time.sleep(0.5)


def _wait_gone(pane: str) -> None:
    """Poll until the pane has no agent, for at most send.start_timeout. One still there is
    left to the pane close that follows: it was idle."""
    deadline = time.monotonic() + config.get("send.start_timeout")
    while herdr.agent(pane) and time.monotonic() < deadline:
        time.sleep(0.5)


def _identity(profile: Profile) -> str:
    return _identity_of(profile.name)


def _identity_of(name: str) -> str:
    if len(name) > PROFILE_PART:
        import hashlib

        return f"{name[: PROFILE_PART - 9]}-{hashlib.sha256(name.encode()).hexdigest()[:8]}"
    return name


def _instance_names(profile: str) -> re.Pattern:
    return re.compile(rf"[a-z0-9]+-[a-z0-9]+-{re.escape(profile)}")


def _agent_name(profile_name: str, pane: str) -> str:
    """<pane>-<profile>. Herdr names are [a-z][a-z0-9_-] only, so pane w4R:p9 reads w4r-p9."""
    return f"{pane.lower().replace(':', '-')}-{_identity_of(profile_name)}"


def _new_pane(profile: Profile, focus: str, new_workspace: bool) -> str:
    """Each instance gets a tab of its own in the caller's workspace, so it stays next to the router that started it. A caller outside a workspace puts the first instance at the root of a new workspace labelled with the profile, and later ones in tabs there. With `new_workspace`, the instance gets a workspace of its own instead, labelled with the focus. Tabs read `<focus>[ N]`, the focus being the title given to `jk send`, else the first line of the brief. The instance works in the profile's cwd or else the caller's folder: the folder its agent started in, so relative paths in a brief resolve the same."""
    sender = os.environ.get("HERDR_PANE_ID")
    caller = ((herdr.agent(sender) if sender else None) or {}).get("cwd")
    cwd = str(profile.cwd or caller or Path.cwd())
    pattern = _instance_names(_identity(profile))
    agents = herdr.call("agent", "list").get("agents", [])
    number = 1 + sum(1 for a in agents if pattern.fullmatch(a.get("name") or ""))
    label = herdr.tab_label(focus, number)
    here = os.environ.get("HERDR_WORKSPACE_ID")
    label_name = herdr.tab_label(focus, 1) if new_workspace else _identity(profile)
    if new_workspace:
        space = None
    elif here:
        space = {"workspace_id": here}
    else:
        spaces = herdr.call("workspace", "list").get("workspaces", [])
        space = next((w for w in spaces if w.get("label") == label_name), None)
    if space is None:
        made = herdr.call("workspace", "create", "--cwd", cwd, "--label", label_name, "--no-focus")
        herdr.call("tab", "rename", made["tab"]["tab_id"], label)
        return made["root_pane"]["pane_id"]
    made = herdr.call(
        "tab", "create", "--workspace", space["workspace_id"], "--cwd", cwd, "--label", label
    )
    return made["root_pane"]["pane_id"]


def _start(profile: Profile, focus: str, new_workspace: bool = False) -> str:
    """Start `jk -p PROFILE` in a new pane, give its agent the instance name and return it."""
    pane = _new_pane(profile, focus, new_workspace)
    name = _agent_name(profile.name, pane)
    folder = ["-C", str(profile.cwd)] if profile.overridden else []  # jk send -C
    # a pane is a new terminal: this session's nesting guard and one-run --config stay here
    env = ["env", "-u", config.get("session_env"), "-u", config.OVERRIDES_ENV, NO_REGISTER + "=1"]
    herdr.call(
        "pane",
        "run",
        pane,
        shlex.join(
            [
                *env,
                "jk",
                "-H",
                profile.agent,
                "--provider",
                profile.provider,
                "-p",
                profile.name,
                *folder,
            ]
        ),
    )
    seen = _wait_for(pane, lambda a: a["agent_status"] in (*READY, "blocked"))
    herdr.call("agent", "rename", pane, name)
    if seen["agent_status"] == "blocked":  # Claude Code's folder trust, for one
        raise JkError(
            f"{name} is waiting for an answer in its tab; answer it there, then send again. "
            "A Claude Code folder-trust prompt stops coming once you start `claude` in "
            f"{profile.path.resolve().parent} (or a folder above it) and trust it"
        )
    return name


def _instances(profile_name: str, kind: str, workspace: str | None) -> list[dict]:
    """The named instances of a profile that run `kind`, in Herdr's order; only those in
    `workspace` when it is given."""
    pattern = _instance_names(_identity_of(profile_name))
    return [
        a
        for a in herdr.call("agent", "list").get("agents", [])
        if a.get("name")
        and pattern.fullmatch(a["name"])
        and a["agent"] == kind
        and (not workspace or a.get("workspace_id") == workspace)
    ]


def _register(profile_name: str, kind: str, pane: str) -> None:
    """Give the agent of a hand-started `jk -p` session its instance name, so send, reply and
    close find it. Waits for Herdr to see the agent; never renames one that has a name."""
    try:
        seen = _wait_for(pane, lambda a: True)
        if seen.get("name"):
            return
        herdr.call("agent", "rename", pane, _agent_name(profile_name, pane))
    except JkError:
        pass  # Herdr never saw an agent, or is not answering: the session runs unnamed


def _refuse_second(profile_name: str, kind: str, workspace: str | None, force: bool) -> None:
    """`jk -p` of a single profile, by hand, where the workspace already has its instance."""
    workspace = workspace or os.environ.get("HERDR_WORKSPACE_ID")
    if force or not workspace:
        return
    me = os.environ.get("HERDR_PANE_ID")
    for a in _instances(profile_name, kind, workspace):
        if a["pane_id"] != me:
            raise JkError(
                f"{profile_name} is a single-instance profile and {a['name']} already runs in "
                f"pane {a['pane_id']} of this workspace; go there, or start another with --force"
            )


def _in_folder(agent: dict, folder: Path) -> bool:
    """Is Herdr's agent working in exactly this folder?"""
    where = agent.get("foreground_cwd") or agent.get("cwd")
    return bool(where) and Path(where).resolve() == folder.resolve()


def _instance(profile: Profile, focus: str) -> str:
    """The name of the instance that gets the brief: the first idle one, or a new one. With
    `jk send -C`, only an idle one in that folder is reused. A single profile's instance gets it
    whatever it is doing; a second one is never started."""
    # only the caller's workspace: never hand off to another
    here = os.environ.get("HERDR_WORKSPACE_ID")
    mine = _instances(profile.name, profile.agent, here)
    for a in mine:
        if a["agent_status"] == "blocked":
            print(f"jk: {a['name']} is waiting for an answer", file=sys.stderr)
    folder = profile.cwd if profile.overridden else None
    idle = next(
        (a for a in mine if a["agent_status"] in READY and (not folder or _in_folder(a, folder))),
        None,
    )
    if profile.single and mine:
        one = idle or mine[0]
        if one["agent_status"] == "blocked":
            raise JkError(f"{one['name']} is waiting for an answer; answer it in its pane first")
        return one["name"]  # a working agent queues the prompt, as a reply to it does
    if idle:
        return idle["name"]
    return _start(profile, focus)


@app.command()
def send(
    profile: ProfileOpt,
    brief: Annotated[str, typer.Argument(help="The task, or - to read it from stdin.")],
    agent: HarnessOpt = None,
    provider: ProviderOpt = None,
    cwd: Annotated[
        str | None,
        typer.Option(
            "--cwd",
            "-C",
            help="The folder the task works in, such as its worktree: the agent starts there, and only an idle instance already there is reused. Refused for a profile pinned to a folder by its cwd, and for a single-instance profile that is already running.",
        ),
    ] = None,
    wait: Annotated[
        bool,
        typer.Option(
            "--wait", help="Sync: wait for the reply and print its last lines, instead of jk reply."
        ),
    ] = False,
    title: Annotated[
        str | None,
        typer.Option(
            "--title",
            help="Name this task's tab after the work, and the caller's workspace too on a session's first send: a few words, cut at 40 characters. Without it a tab takes the brief's first line and a new workspace is named <profile>.",
        ),
    ] = None,
    new_workspace: Annotated[
        bool,
        typer.Option(
            "--new-workspace",
            help="Start a new instance in a workspace of its own, without moving focus. It gets no reply line, so it reports nothing back; close its workspace yourself.",
        ),
    ] = False,
) -> None:
    """From inside Herdr: hand a task to an idle instance of PROFILE, or start one in a new tab of the caller's workspace. Returns at once: the agent reports back with jk reply. For a new session instead, run jk close -p PROFILE first."""
    _need_herdr("send")
    prof = load(profile, agent=agent, provider=provider)
    if cwd and prof.cwd:
        raise JkError(
            f"{prof.name} is pinned to {prof.cwd}: -C is not allowed for it; send without -C"
        )
    if cwd and prof.single and (running := _instances(prof.name, prof.agent, None)):
        where = ", ".join(
            f"{a['name']} in workspace {a['workspace_id']}, pane {a['pane_id']}" for a in running
        )
        raise JkError(
            f"{prof.name} allows only one instance and it is already running ({where}); "
            "-C cannot start another: close it first"
        )
    if cwd:  # load again: skills and MCP servers are looked up from the folder
        prof = load(profile, agent=agent, provider=provider, cwd=cwd)
    get_adapter(prof.agent).validate(prof)  # a launch's checks, without its session files
    if not PROFILE_NAME.fullmatch(prof.name):
        raise JkError(
            f"{prof.name} cannot name a Herdr agent: a-z first, then a-z, 0-9, - or _, "
            f"at most {NAME_MAX}"
        )
    if wait and new_workspace:
        raise JkError("--wait needs a reply, and a --new-workspace instance sends none")
    text = _text(brief, "brief")
    here = os.environ.get("HERDR_WORKSPACE_ID")
    if (
        title and here and not new_workspace
    ):  # name the workspace once, on the session's first send: it holds only the caller
        others = [
            a
            for a in herdr.call("agent", "list").get("agents", [])
            if a.get("workspace_id") == here and a.get("pane_id") != os.environ.get("HERDR_PANE_ID")
        ]
        if not others:
            herdr.rename_workspace(here, title)
    if new_workspace:  # never reuses one, so a single profile gets one per workspace
        name = _start(prof, title or text, new_workspace=True)
    else:
        name = _instance(prof, title or text)
    sender = os.environ.get("HERDR_PANE_ID")
    if sender and not wait and not new_workspace:  # with --wait the sender reads the reply itself
        text = text.rstrip("\n") + REPLY_FOOTER.format(pane=sender)
    path = _brief_file(name, text)
    line = f"Read {path} and do the task in it."
    herdr.call("agent", "prompt", name, line, *(["--wait"] if wait else []))
    if wait:
        # `recent`: `recent-unwrapped` missed Claude Code's reply (checked 2026-11-29)
        print(herdr.run("agent", "read", name, "--source", "recent", "--lines", "40"), end="")
    print(f"jk: sent to {name}: {path}", file=sys.stderr)


@app.command()
def reply(
    to: Annotated[str, typer.Option("--to", help="The sender's Herdr pane, as the brief says.")],
    report: Annotated[str, typer.Argument(help="The report, or - to read it from stdin.")],
) -> None:
    """From inside Herdr: hand a report back to the agent that sent you a brief."""
    _need_herdr("reply")
    text = _text(report, "report")
    me = os.environ.get("HERDR_PANE_ID", "")
    name = ((herdr.agent(me) if me else None) or {}).get("name") or me or "a worker"
    path = _brief_file(f"reply-{name.replace(':', '-')}", text)
    try:
        herdr.call("agent", "prompt", to, f"Reply from {name}: read {path}")
    except herdr.HerdrError as e:  # the sender's agent is gone, or waits for an answer
        raise JkError(
            f"could not reach the sender in pane {to} ({e}); the report is in {path}"
        ) from None
    print(f"jk: replied to {to}: {path}", file=sys.stderr)


@app.command()
def close(
    target: Annotated[
        str | None,
        typer.Argument(
            metavar="NAME", help="Close only this agent's pane, by the agent's name (w4r-p9-dev)."
        ),
    ] = None,
    profile: Annotated[
        str | None,
        typer.Option(
            "--profile",
            "-p",
            help="Only this profile's instances.",
            autocompletion=complete_profiles,
        ),
    ] = None,
    agent: HarnessOpt = None,
    provider: ProviderOpt = None,
    workspace: Annotated[
        str | None,
        typer.Option(
            "--workspace", "-w", help="Close in this workspace id instead of the current one."
        ),
    ] = None,
    all_workspaces: Annotated[
        bool,
        typer.Option(
            "--all-workspaces", help="Close in every workspace, not just the current one."
        ),
    ] = False,
) -> None:
    """From inside Herdr: end the finished (idle or done) instances of PROFILE, or of every
    profile, in the CURRENT workspace only, and close their panes; a profile's workspace closes
    once nothing else is in it. Other workspaces are untouched unless --workspace ID or
    --all-workspaces says so. With NAME, close only that agent's pane, single instances too."""
    _need_herdr("close")
    if workspace and all_workspaces:
        raise JkError("use either --workspace or --all-workspaces, not both")
    scope = None if all_workspaces else workspace or os.environ.get("HERDR_WORKSPACE_ID")
    if not all_workspaces and not scope:
        raise JkError(
            "jk close: no current workspace (HERDR_WORKSPACE_ID); pass --workspace ID or --all-workspaces"
        )
    if profile:
        kind, name = find(profile, agent, provider)  # no load: skills are not needed
        profiles = [(_identity_of(name), kind)]
    else:
        profiles = []
        for e in list_profiles():
            if (agent and e.agent != agent) or (provider and e.provider != provider):
                continue
            if e.error:
                print(f"jk: close: skipping {e.name}: {e.error}", file=sys.stderr)
            elif e.single and not target:  # only -p or NAME closes a single instance
                continue
            else:
                profiles.append((_identity_of(e.name), e.agent))
    me = os.environ.get("HERDR_PANE_ID")
    agents = herdr.call("agent", "list").get("agents", [])
    finished = [
        a
        for a in agents
        if a.get("name")
        and (not target or a["name"] == target)
        and a["pane_id"] != me  # never the caller
        and (scope is None or a.get("workspace_id") == scope)
        and a["agent_status"] in READY
        and any(
            a["agent"] == kind and _instance_names(n).fullmatch(a["name"]) for n, kind in profiles
        )
    ]
    if target and not finished:  # asked for one by name: say why it stays
        found = next((a for a in agents if a.get("name") == target), None)
        if not found:
            why = "no agent has that name"
        elif found["pane_id"] == me:
            why = "it is this pane"
        elif scope and found.get("workspace_id") != scope:
            why = (
                f"it is in workspace {found['workspace_id']}; pass --workspace or --all-workspaces"
            )
        elif found["agent_status"] not in READY:
            why = f"it is {found['agent_status']}, not finished"
        else:
            why = "it is not an instance of a matching profile"
        raise JkError(f"jk close: not closing {target}: {why}")
    if not finished:
        print("jk: no finished instances to close", file=sys.stderr)
        return
    for a in finished:  # a graceful exit lets jk remove its session folder
        herdr.call("agent", "prompt", a["pane_id"], get_adapter(a["agent"]).quit)
    for a in finished:
        _wait_gone(a["pane_id"])
    labels = {
        w["workspace_id"]: w.get("label") for w in herdr.call("workspace", "list")["workspaces"]
    }
    names = {n for n, _ in profiles}
    by_space: dict[str, list[dict]] = {}
    for a in finished:
        by_space.setdefault(a["workspace_id"], []).append(a)
    for space, closing in by_space.items():
        panes = {p["pane_id"] for p in herdr.call("pane", "list", "--workspace", space)["panes"]}
        if labels.get(space) in names and panes <= {a["pane_id"] for a in closing}:
            herdr.call("workspace", "close", space)
            print(
                f"jk: closed workspace {labels[space]} ({len(closing)} finished)", file=sys.stderr
            )
            continue
        for a in closing:
            herdr.call("pane", "close", a["pane_id"])
            print(f"jk: closed {a['name']} (pane {a['pane_id']})", file=sys.stderr)


# ---------------------------------------------------------------- listing


def _tokens(n: int) -> str:
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


# `jk ls` columns, in table order: the name --columns and --json use, and the table's header.
LS_COLUMNS = {
    "harness": "HARNESS",
    "provider": "PROVIDER",
    "name": "NAME",
    "skills": "SKILLS",
    "context": "CONTEXT",
    "model": "MODEL",
    "price": "$/1M IN/OUT",
    "turns": f"{prices.TURNS} TURNS",
    "description": "DESCRIPTION",
    "pinned": "PINNED",
    "skill_names": "SKILL NAMES",
}


def _record(e) -> dict:
    """One profile as `jk ls --json` prints it; null is what `jk measure` has not stored."""
    c = e.cost
    return {
        "harness": e.agent,
        "provider": e.provider,
        "name": e.name,
        "skills": e.skills,
        "context": e.context["tokens"] if e.context else None,
        "model": e.model or None,
        "price": {"input": c["input"], "output": c["output"]} if c else None,
        "turns": c["turns_100"] if c else None,
        "description": e.description or None,
        "pinned": str(e.cwd) if e.cwd else None,
        "skill_names": list(e.skill_names),
        "error": e.error or None,
    }


def _cells(e, tty: bool) -> dict[str, str]:
    """One profile's values as text: for people in a terminal, else for the tab-separated lines."""
    r = _record(e)
    price = f"${r['price']['input']:.2f}/${r['price']['output']:.2f}" if r["price"] else ""
    turns = f"${r['turns']:.2f}" if r["turns"] is not None else ""
    size = "" if r["context"] is None else (_tokens if tty else str)(r["context"])
    cells = {
        **r,
        "skills": str(r["skills"]),
        "context": size,
        "model": r["model"] or "",
        "price": price,
        "turns": turns,
        "description": r["error"] or r["description"] or "",
        "pinned": r["pinned"] or "",
        "skill_names": (", " if tty else ",").join(r["skill_names"]),
    }
    if not tty:
        cells["pinned"] = f"pinned:{r['pinned']}" if r["pinned"] else "-"
    return cells


def _vim(text: str) -> None:
    if not sys.stdout.isatty():
        raise JkError("--vim needs a terminal")
    if not shutil.which("vim"):
        raise JkError("--vim: vim is not installed")
    # read-only, one line per profile; `-` reads the text from stdin and keys from the terminal
    subprocess.run(["vim", "-R", "-c", "set nowrap", "-"], input=text, text=True, check=False)


@app.command("ls")
def ls(
    agent: Annotated[
        str | None,
        typer.Option(
            "--harness", "-H", help="Only this harness's profiles.", autocompletion=complete_agents
        ),
    ] = None,
    provider: ProviderOpt = None,
    verbose: Annotated[
        int,
        typer.Option(
            "--verbose",
            "-v",
            count=True,
            help="Show harness, provider, skills, context, costs and description; "
            "-vvv also lists each profile's pinned folder and skill names.",
        ),
    ] = 0,
    columns: Annotated[
        str | None,
        typer.Option(
            "--columns",
            help=f"Only these columns, in this order, comma-separated: {', '.join(LS_COLUMNS)}. "
            "Overrides -v.",
        ),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option(
            "--json",
            help="A JSON array with every field (or those in --columns, plus error).",
        ),
    ] = False,
    vim: Annotated[
        bool,
        typer.Option("--vim", help="Open the output in vim, read-only and unwrapped."),
    ] = False,
) -> None:
    """List profile names and models (also bare `jk`). Use --verbose for details."""
    if agent:
        get_adapter(agent)
    keys = None
    if columns is not None:
        keys = [k.strip().lower() for k in columns.split(",") if k.strip()]
        if not keys or set(keys) - set(LS_COLUMNS):
            raise JkError(f"--columns takes: {', '.join(LS_COLUMNS)}")
    rows = [
        e
        for e in list_profiles()
        if (not agent or e.agent == agent) and (not provider or e.provider == provider)
    ]
    if not rows:
        print(f"no {agent + ' ' if agent else ''}profiles in {profiles_root()}", file=sys.stderr)
        if not as_json:
            return
    if as_json:
        records = [_record(e) for e in rows]
        if keys:
            records = [{k: r[k] for k in [*keys, "error"]} for r in records]
        text = json.dumps(records, indent=2)
        _vim(text + "\n") if vim else print(text)
        return
    full = verbose or keys  # more than the plain name and model
    shown = keys or (
        list(LS_COLUMNS)[: None if verbose >= 3 else -2] if verbose else ["name", "model"]
    )
    if vim:  # aligned like the table, but nothing cut or wrapped
        table = [[LS_COLUMNS[k] for k in shown]]
        for e in rows:
            cells = _cells(e, tty=True)
            table.append([" ".join(cells[k].split()) or "-" for k in shown])
        widths = [max(map(len, col)) for col in zip(*table)]
        _vim("".join("  ".join(map(str.ljust, r, widths)).rstrip() + "\n" for r in table))
        return

    if not sys.stdout.isatty():
        for e in rows:
            cells = _cells(e, tty=False)
            print("\t".join(cells[k] for k in shown))
        return
    from rich.console import Console
    from rich.table import Table

    table = Table(box=None, header_style="bold")
    for k in shown:
        table.add_column(
            LS_COLUMNS[k],
            no_wrap=bool(full) and k in ("name", "model"),
            justify="right" if k in ("context", "price", "turns") else "left",
        )
    for e in rows:
        cells = _cells(e, tty=True)
        if e.error:
            cells["description"] = f"[red]{e.error}[/red]"
        table.add_row(*(cells[k] or "[dim]-[/dim]" for k in shown))
    width = max(120, shutil.get_terminal_size().columns) if full else None
    Console(width=width).print(table)


app.command("list", help="Same as `jk ls`.")(ls)


@app.command()
def version() -> None:
    """Print jk's version, and the last commit of the checkout it runs from."""
    print(f"jk {metadata.version('jumpkit')}")
    # a copy (not a checkout) has no .git, and git must not pick up a repo above it
    if not (config.CHECKOUT / ".git").exists():
        print("commit unknown: not running from a git checkout")
        return
    log = ["git", "-C", str(config.CHECKOUT), "log", "-1", "--format=commit %h %cs"]
    out = subprocess.run(log, capture_output=True, text=True, check=False)
    print(out.stdout.strip() or f"commit unknown: {out.stderr.strip()}")


@app.command()
def skills(
    query: Annotated[
        str, typer.Argument(help="Part of a name.", autocompletion=complete_skills)
    ] = "",
) -> None:
    """List every skill a profile can name: name, origin, path, description."""
    found = [s for s in catalog(Path.cwd()) if query in s.name]
    if not sys.stdout.isatty():
        for s in found:
            print(f"{s.name}\t{s.origin}\t{s.path}")
        return
    home = str(Path.home())
    rows = [["NAME", "ORIGIN", "PATH", "DESCRIPTION"]]
    rows += [
        [s.name, s.origin, str(s.path).replace(home, "~", 1), description(s.path)] for s in found
    ]
    for line in _columns(rows):
        print(line)


# ---------------------------------------------------------------- install / uninstall


def _bundled() -> Path:
    return config.path(config.get("profiles.bundled"))


def _skill_dest() -> Path:
    return config.path(config.get("skill.dest"))


def _skills(*args: str) -> None:
    """Run `npx skills <args>` on the jumpkit skill, globally, without prompts."""
    cmd = ["npx", "--yes", "skills", *args, "-g", "-s", "jumpkit", "-y"]
    if subprocess.run(cmd, check=False).returncode:
        raise JkError(f"failed: {shlex.join(cmd)}")


def _skill_source() -> str:
    """The git URL the skill is installed from: skill.source, else the checkout's origin."""
    if source := config.get("skill.source"):
        return source
    git = ["git", "-C", str(config.CHECKOUT), "remote", "get-url", "origin"]
    found = subprocess.run(git, check=False, capture_output=True, text=True)
    if found.returncode:
        raise JkError("no git remote for the jumpkit skill; set skill.source to its git URL")
    return found.stdout.strip()


def _drop_old_link(dest: Path) -> None:
    """Remove the symlink older `jk install skill` made, so the copy can take its place."""
    if dest.is_symlink():
        dest.unlink()
        print(f"unlink  {dest}")


def _shells() -> dict[str, Path]:
    return {shell: config.path(p) for shell, p in config.get("completion").items()}


def _source(source: Path | None) -> Path:
    source = (source or _bundled()).expanduser().absolute()
    if not source.is_dir():
        raise JkError(f"no profiles at {source}; pass --from DIR")
    return source


def _profiles_in(folder: Path) -> list[tuple[str, str, Path]]:
    """Every launchable <harness>/<provider>/<name> directory; shared bases are excluded."""
    found = []
    for agent in ADAPTERS:
        base = folder / agent
        for provider in sorted(base.iterdir()) if base.is_dir() else []:
            if provider.is_dir():
                found.extend(
                    (agent, provider.name, p)
                    for p in sorted(provider.iterdir())
                    if (p / FILE).is_file()
                )
    return found


def _shell(shell: str | None) -> str:
    shell = shell or Path(os.environ.get("SHELL", "")).name
    shells = _shells()
    if shell not in shells:
        raise JkError(f"unsupported shell {shell or '(none)'}; pass one of {', '.join(shells)}")
    return shell


def _script(shell: str) -> str:
    script = get_completion_script(prog_name="jk", complete_var="_JK_COMPLETE", shell=shell)
    return script.rstrip("\n") + "\n"  # ends in a newline, like the copy dotfiles track


SourceOpt = Annotated[
    Path | None,
    typer.Option(
        "--from",
        help="Folder of <harness>/<provider>/<name> profiles. Default: profiles.bundled, if that folder exists.",
    ),
]
ShellArg = Annotated[
    str | None,
    typer.Argument(help="zsh, bash or fish. Default: from $SHELL.", autocompletion=complete_shells),
]

install_app = typer.Typer(help="Install the profiles, the jumpkit skill and shell completion.")
uninstall_app = typer.Typer(help="Remove what `jk install` made; never a real profile folder.")
app.add_typer(install_app, name="install")
app.add_typer(uninstall_app, name="uninstall")


@install_app.command("profiles")
def install_profiles(
    source: SourceOpt = None,
    force: Annotated[
        bool, typer.Option("--force", help="Replace links that point elsewhere.")
    ] = False,
) -> None:
    """Link every <harness>/<provider>/<name> profile into the profiles root."""
    source = _source(source)
    root = profiles_root()
    for agent, provider, folder in _profiles_in(source):
        dest, ref = root / agent / provider / folder.name, f"{agent}/{provider} {folder.name}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_symlink() and dest.readlink() == folder:
            print(f"ok      {ref}")
        elif dest.is_symlink() and force:
            dest.unlink()
            dest.symlink_to(folder)
            print(f"relink  {ref} -> {folder}")
        elif dest.is_symlink() or dest.exists():
            what = f"a link to {dest.readlink()}" if dest.is_symlink() else "a real folder"
            print(f"skip    {ref}: {dest} is {what}", file=sys.stderr)
        else:
            dest.symlink_to(folder)
            print(f"link    {ref} -> {folder}")


@install_app.command("skill")
def install_skill() -> None:
    """Copy the jumpkit skill from git into each agent with `npx skills add` (config: skill.*)."""
    source = _skill_source()
    _drop_old_link(_skill_dest())
    _skills("add", source, "--copy", "-a", *config.get("skill.agents"))


@install_app.command("completion")
def install_completion(
    shell: ShellArg = None,
    print_only: Annotated[bool, typer.Option("--print", help="Print the script instead.")] = False,
) -> None:
    """Write the completion script where the shell looks for it. Never edits rc files."""
    shell = _shell(shell)
    if print_only:
        print(_script(shell), end="")
        return
    path = _shells()[shell]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_script(shell))
    print(f"wrote   {path}")
    hint = {
        "zsh": f"{path.parent} must be on fpath before compinit: fpath+={path.parent}",
        "bash": f"your bashrc must source it: source {path}",
        "fish": "fish loads it on its own",
    }[shell]
    print(f"jk: {hint}", file=sys.stderr)


@install_app.callback(invoke_without_command=True)
def install_all(ctx: typer.Context) -> None:
    """With no argument: profiles, skill and completion."""
    if ctx.invoked_subcommand is None:
        if (
            _bundled().is_dir()
        ):  # the tool ships no profiles: a checkout without profiles/ skips them
            install_profiles()
        install_skill()
        install_completion()


@uninstall_app.command("profiles")
def uninstall_profiles(source: SourceOpt = None) -> None:
    """Remove the root's links into a folder (default: profiles.bundled)."""
    source, root = _source(source), profiles_root()
    for agent in ADAPTERS:
        base = root / agent
        for provider in sorted(base.iterdir()) if base.is_dir() else []:
            for dest in sorted(provider.iterdir()) if provider.is_dir() else []:
                if dest.is_symlink() and dest.readlink().parent == source / agent / provider.name:
                    dest.unlink()
                    print(f"unlink  {agent}/{provider.name}/{dest.name}")


@uninstall_app.command("skill")
def uninstall_skill() -> None:
    """Remove the jumpkit skill `jk install skill` added, with `npx skills remove`."""
    _drop_old_link(_skill_dest())
    # no -a: with it, the shared ~/.agents/skills copy pi reads stays behind; a no-op when absent
    _skills("remove")


@uninstall_app.command("completion")
def uninstall_completion(shell: ShellArg = None) -> None:
    """Remove the completion script, if it is the one jk wrote."""
    shell = _shell(shell)
    path = _shells()[shell]
    if path.is_file() and path.read_text() == _script(shell):
        path.unlink()
        print(f"removed {path}")
    elif path.exists():
        print(f"skip    {path} is not jk's script", file=sys.stderr)


@uninstall_app.callback(invoke_without_command=True)
def uninstall_all(ctx: typer.Context) -> None:
    """With no argument: profiles, skill and completion."""
    if ctx.invoked_subcommand is None:
        if _bundled().is_dir():
            uninstall_profiles()
        uninstall_skill()
        uninstall_completion()


@app.command()
def doctor() -> int:
    """Check the agents, the jumpkit skill, the profile links and completion."""
    failed = False

    def check(ok: bool, text: str, fix: str = "") -> None:
        nonlocal failed
        failed |= not ok
        print(("✓ " if ok else "✗ ") + text + ("" if ok or not fix else f"  (fix: {fix})"))

    for name, adapter in sorted(ADAPTERS.items()):
        found = shutil.which(adapter.binary)
        print(f"{'✓' if found else '·'} {name}: {found or adapter.binary + ' not on PATH'}")
    dest = _skill_dest()
    installed = (dest / "SKILL.md").is_file() and (
        not dest.is_symlink() or dest.resolve() == config.CHECKOUT / ".claude/skills/jumpkit"
    )
    check(installed, f"skill {dest}", "jk install skill")
    root, bundled = profiles_root(), _bundled()
    if bundled.is_dir():
        for agent, provider, folder in _profiles_in(bundled):
            dest = root / agent / provider / folder.name
            linked = dest.is_symlink() and dest.readlink() == folder
            check(linked, f"profile {agent}/{provider} {folder.name} linked", "jk install profiles")
    for e in list_profiles():
        if e.error:
            fix = (
                f"jk rm -H {e.agent} --provider {e.provider} {e.name}"
                if e.agent in ADAPTERS
                else f"move {e.path} into an agent folder"
            )
            check(False, f"profile {e.label}: {e.error}", fix)
    try:
        shell = _shell(None)
    except JkError:
        print("· completion: unknown shell")
    else:
        path = _shells()[shell]
        current = path.is_file() and path.read_text() == _script(shell)
        check(current, f"completion {path}", f"jk install completion {shell}")
    return 1 if failed else 0


# ---------------------------------------------------------------- new / rm / measure


def _ask(question):
    """Ask one questionary question; Ctrl-C or Esc stops `jk new` without writing."""
    answer = question.ask()
    if answer is None:
        raise typer.Exit(1)
    return answer


def _skill_choices(work: Path) -> list:
    """One choice per catalog skill, as a table of name, origin and description under a
    header row; a name shadowed by an earlier source gets origin:name. The path shows on
    the highlighted row."""
    seen: set[str] = set()
    rows, picks = [["NAME", "ORIGIN", "DESCRIPTION"]], []
    for s in catalog(work):
        value = s.name if s.name not in seen else f"{s.origin}:{s.name}"
        seen.add(s.name)
        rows.append([value, s.origin, description(s.path)])
        picks.append((value, str(s.path)))
    if not picks:
        return []
    header, *lines = _columns(rows, indent=7)  # pointer and [x]
    return [questionary.Separator("    " + header)] + [
        questionary.Choice(line, value=v, description=path)
        for line, (v, path) in zip(lines, picks, strict=True)
    ]


@app.command()
def new(
    name: Annotated[str | None, typer.Argument(help="Profile name; asked when missing.")] = None,
    agent: HarnessOpt = None,
    provider: ProviderOpt = None,
    skill: Annotated[
        list[str] | None, typer.Option("--skill", "-s", autocompletion=complete_skills)
    ] = None,
    sets: Annotated[
        list[str] | None,
        typer.Option(
            "--set",
            help="KEY=VALUE for one of the agent's keys, e.g. mcp=context7. "
            "List keys take repeats or commas.",
            autocompletion=complete_sets,
        ),
    ] = None,
    description: Annotated[str | None, typer.Option("--description", "-d")] = None,
    cwd: Annotated[str | None, typer.Option("--cwd", help="Where the agent starts.")] = None,
    into: Annotated[
        Path | None,
        typer.Option(
            "--in",
            help="Create it in this folder of <harness>/<provider>/<name> profiles, linked into the root.",
        ),
    ] = None,
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Ask nothing: flags and defaults only.")
    ] = False,
) -> None:
    """Create a profile. In a terminal, asks for whatever the flags leave out."""
    root = profiles_root()
    asking = sys.stdin.isatty() and not yes
    if agent is None and asking:
        agent = _ask(
            questionary.select(
                "Harness:", choices=sorted(ADAPTERS), default=config.get("default_harness")
            )
        )
    agent = agent or config.get("default_harness")
    adapter = get_adapter(agent)
    provider = selected_provider(agent, provider)

    def taken(n: str) -> str | None:
        if not n or "/" in n or n.startswith((".", "-")):
            return f"'{n}' cannot be a profile name"
        here = root / agent / provider / n
        if here.is_symlink() and not here.exists():
            return f"{here} is a broken link to {here.readlink()}; remove it: jk rm -H {agent} --provider {provider} {n}"
        if here.exists():
            return f"{here} already exists"
        return None

    if name is None:
        if not asking:
            raise JkError("pass a profile name")
        name = _ask(questionary.text("Profile name:", validate=lambda n: taken(n) or True))
    if problem := taken(name):
        raise JkError(problem)
    if asking:
        if description is None:
            description = _ask(
                questionary.text(
                    "Description:", validate=lambda d: bool(d.strip()) or "a profile needs one"
                )
            )
        if cwd is None:
            cwd = (
                _ask(
                    questionary.path(
                        "Working directory (blank: wherever jk runs):", only_directories=True
                    )
                )
                or None
            )
    work = Path(cwd).expanduser() if cwd else Path.cwd()
    options = _parse_sets(sets or [], agent)  # --set fills the agent's keys; questions the rest
    if asking:
        if skill is None:
            skill = _ask(
                questionary.checkbox(
                    "Skills (type to filter, space to pick):",
                    choices=_skill_choices(work),
                    use_search_filter=True,
                    use_jk_keys=False,
                )
            )
        suggested = _model_choices(agent, provider) if "model" in adapter.schema else []
        if suggested and not options.get("model"):
            options["model"] = _ask(questionary.select("Model:", choices=suggested))
        for key, question, offered in adapter.choices(work):  # lists this agent can pick from
            asked = offered and key not in options
            if asked and (picked := _ask(questionary.checkbox(question, choices=offered))):
                options[key] = picked
        if into is None and _bundled().is_dir():
            where = _ask(
                questionary.select(
                    "Where should it live?",
                    choices=[
                        questionary.Choice("profiles root (local to this machine)", value="root"),
                        questionary.Choice(
                            f"{_bundled()} (tracked, linked into the root)", value="bundled"
                        ),
                    ],
                )
            )
            into = _bundled() if where == "bundled" else None
    folder = (into.expanduser().absolute() if into else root) / agent / provider / name
    if folder.exists():
        raise JkError(f"{folder} already exists")
    # everything resolves before anything is written
    resolve(skill or [], folder, work)
    adapter.validate(
        Profile(name, folder, agent=agent, provider=provider, cwd=work, options=options)
    )
    if not (description or "").strip():
        raise JkError("pass a description with -d: every profile needs one")
    if "model" in adapter.schema and not options.get("model"):
        options["model"] = config.get("allowed_models")[agent][provider][0]
    from jk.profile import allowed_model

    allowed_model(agent, provider, options.get("model"))
    data: dict = {"name": name, "description": description.strip()}
    if cwd:
        data["cwd"] = cwd
    data["skills"] = skill or []
    data |= {k: v for k, v in options.items() if v}
    folder.mkdir(parents=True)
    write_config(folder, data)
    (folder / "AGENTS.md").write_text("")
    if into:
        (root / agent / provider).mkdir(parents=True, exist_ok=True)
        (root / agent / provider / name).symlink_to(folder)
    print(f"created {folder}" + (f" (linked as {root / agent / name})" if into else ""))
    print(
        f"jk: write the prompt in {folder / 'AGENTS.md'}; check it with jk -H {agent} --provider {provider} -p {name} --dry-run",
        file=sys.stderr,
    )


@app.command()
def rm(
    profiles: Annotated[
        list[str] | None,
        typer.Argument(
            help="Profiles; in a terminal, none = pick from a list.",
            autocompletion=complete_profiles,
        ),
    ] = None,
    agent: HarnessOpt = None,
    provider: ProviderOpt = None,
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Delete real folders without asking.")
    ] = False,
) -> None:
    """Remove profiles: a link is unlinked; real folders are deleted after you confirm."""
    if agent:
        get_adapter(agent)
    if profiles:
        paths = [
            profiles_root() / a / selected_provider(a, provider) / n
            for a, n in (find(p, agent, provider) for p in profiles)
        ]
    else:
        if not sys.stdin.isatty():
            raise JkError("pass the profiles to remove")
        rows = [
            e
            for e in list_profiles()
            if e.agent != "?"
            and (not agent or e.agent == agent)
            and (not provider or e.provider == provider)
        ]
        broken = {e.path for e in rows if e.link and not e.path.exists()}
        rows.sort(key=lambda e: e.path not in broken)  # broken links first: the likely picks
        if not rows:
            raise JkError(f"no {agent + ' ' if agent else ''}profiles in {profiles_root()}")

        def kind(e) -> list[str]:
            if e.path in broken:
                return ["broken link", f"-> {e.link} (missing)"]
            return ["link" if e.link else "folder", e.error or e.description or ""]

        table = [["AGENT", "NAME", "KIND", "DESCRIPTION"]] + [
            [e.agent, e.name, *kind(e)] for e in rows
        ]
        header, *lines = _columns(table, indent=7)  # pointer and [x]; the header skips the box
        choices = [questionary.Separator("    " + header)] + [
            questionary.Choice(line, value=e.path) for line, e in zip(lines, rows, strict=True)
        ]
        paths = _ask(questionary.checkbox("Remove which profiles?", choices=choices))
    folders = [p for p in paths if not p.is_symlink()]
    if folders and not yes:
        if not sys.stdin.isatty():
            raise JkError(f"{', '.join(map(str, folders))}: real folders; pass --yes to delete")
        listed = "".join(f"\n  {p}" for p in folders)
        if not _ask(
            questionary.confirm(f"Delete these and everything in them?{listed}", default=False)
        ):
            raise typer.Exit(1)
    # the folders live links point to (tracked profiles, usually): deleted only on an
    # explicit yes in a terminal, never by --yes
    targets = [p.resolve() for p in paths if p.is_symlink() and p.exists()]
    drop: set[Path] = set()
    if targets and sys.stdin.isatty():
        listed = "".join(f"\n  {t}" for t in targets)
        question = f"Also delete the folders these links point to?{listed}"
        if _ask(questionary.confirm(question, default=False)):
            drop = set(targets)
    for path in paths:
        if path.is_symlink():
            target, alive, link = path.resolve(), path.exists(), path.readlink()
            path.unlink()
            if target in drop:
                shutil.rmtree(target)
                print(f"unlinked {path} and deleted {target}")
            elif alive:
                print(f"unlinked {path}; the profile is still at {target}")
            else:
                print(f"unlinked {path} (broken: {link} is gone)")
        else:
            shutil.rmtree(path)
            print(f"deleted {path}")


@app.command()
def measure(
    profiles: Annotated[
        list[str] | None,
        typer.Argument(
            help="Profiles; default: all of the chosen agents.", autocompletion=complete_profiles
        ),
    ] = None,
    agent: Annotated[
        list[str] | None,
        typer.Option(
            "--harness", "-H", help="Harness; repeatable.", autocompletion=complete_agents
        ),
    ] = None,
    provider: ProviderOpt = None,
    all_agents: Annotated[
        bool, typer.Option("--all-agents", help="Every agent's profiles.")
    ] = False,
) -> int:
    """Start real sessions to measure context size, price it at the model's list price, and
    store both in each profile.yaml."""
    if profiles:
        pick = agent[0] if agent and len(agent) == 1 else None
        pairs = [
            (a, n, selected_provider(a, provider))
            for a, n in (find(p, pick, provider) for p in profiles)
        ]
    else:
        agents = sorted(ADAPTERS) if all_agents else agent
        if not agents:
            if not sys.stdin.isatty():
                raise JkError("pass profiles, -H HARNESS or --all-agents")
            choice = _ask(
                questionary.select(
                    "Measure which agents' profiles?", choices=["all", *sorted(ADAPTERS)]
                )
            )
            agents = sorted(ADAPTERS) if choice == "all" else [choice]
        for a in agents:
            get_adapter(a)
        pairs = [
            (e.agent, e.name, e.provider)
            for e in list_profiles()
            if not e.error and e.agent in agents and (not provider or e.provider == provider)
        ]
    failed = 0
    for owner, name, route, tokens, turns, error in measure_all(pairs):
        if error:
            failed += 1
            print(f"{owner}/{route}\t{name}\tfailed: {error}", file=sys.stderr)
        else:
            priced = f"${turns:.2f}/{prices.TURNS} turns" if turns is not None else "unpriced"
            print(f"{owner}/{route}\t{name}\t{_tokens(tokens)}\t{priced}")
    return 1 if failed else 0


# ---------------------------------------------------------------- entry points


def main(argv: list[str] | None = None) -> int:
    from typer._click.exceptions import ClickException
    from typer.exceptions import Abort

    try:
        rv = app(args=argv, prog_name="jk", standalone_mode=False)
    except JkError as e:
        print(f"jk: {e}", file=sys.stderr)
        return 1
    except ClickException as e:
        e.show()
        return e.exit_code
    except Abort:
        return 1
    return rv if isinstance(rv, int) else 0


def entry() -> None:
    sys.exit(main())
