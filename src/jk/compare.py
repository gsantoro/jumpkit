"""Compare the same tasks done two ways, side by side: one plain Claude Code session with
everything loaded, against jk (a router profile you choose, and the workers it sends to).

Costs come from the Claude Code transcripts (~/.claude/projects/*/*.jsonl), priced with jk's own
price catalogue, so both arms are counted the same way. Quality is yours to judge: the report
writes the answers next to each other and a blank score sheet.

    mise run compare:new       # write a tasks file by answering questions
    mise run compare:plain     # runs the plain arm headless
    mise run compare:jk        # you run the router arm, it measures
    mise run compare:report    # the side-by-side table

Every question can also be answered by an argument (python -m jk.compare plain --help).
"""

import argparse
import json
import shlex
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from ruamel.yaml import YAML

from jk import prices

PROJECTS = Path.home() / ".claude" / "projects"
PLAIN_MODEL = "claude-sonnet-5-5"
EVALS = Path("evals")


@dataclass
class Stats:
    """What one session cost, from its transcript."""

    session: str
    model: str = ""
    turns: int = 0
    first_context: int = 0
    peak_context: int = 0
    output_tokens: int = 0
    cost: float = 0.0
    unpriced: bool = False
    first_prompt: str = ""


@dataclass
class Arm:
    name: str
    sessions: list[Stats] = field(default_factory=list)

    def total(self) -> dict:
        s = self.sessions
        return {
            "sessions": len(s),
            "turns": sum(x.turns for x in s),
            "cost": round(sum(x.cost for x in s), 4),
            "output_tokens": sum(x.output_tokens for x in s),
            "first_context_median": _median([x.first_context for x in s]),
            "peak_context_max": max((x.peak_context for x in s), default=0),
            "unpriced": any(x.unpriced for x in s),
        }


def _median(values: list[int]) -> int:
    values = sorted(values)
    return values[len(values) // 2] if values else 0


def load_tasks(path: Path) -> list[dict]:
    """[{id, prompt}], from a YAML list. `id` defaults to t1, t2, …"""
    data = YAML(typ="safe").load(path.read_text()) or []
    if not isinstance(data, list) or not data:
        raise SystemExit(f"{path}: expected a non-empty list of tasks")
    tasks = []
    for i, t in enumerate(data, 1):
        prompt = t.get("prompt") if isinstance(t, dict) else t
        if not isinstance(prompt, str) or not prompt.strip():
            raise SystemExit(f"{path}: task {i} has no prompt")
        tasks.append(
            {"id": str(t.get("id", f"t{i}")) if isinstance(t, dict) else f"t{i}", "prompt": prompt}
        )
    return tasks


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return " ".join(x.get("text", "") for x in content if isinstance(x, dict))


def session_stats(path: Path, catalogue: dict) -> Stats | None:
    """Cost, turns and context sizes of one transcript; None when it has no model turn.
    An assistant message is counted once however many records repeat it."""
    seen: dict[str, dict] = {}
    first_prompt = ""
    for line in path.read_text().splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("type") == "user" and not first_prompt:
            first_prompt = _text(d.get("message", {}).get("content", ""))
        if d.get("type") == "assistant" and d.get("message", {}).get("usage"):
            m = d["message"]
            seen[m.get("id") or d.get("uuid") or str(len(seen))] = m
    if not seen:
        return None
    st = Stats(session=path.stem, first_prompt=first_prompt[:300])
    for i, m in enumerate(seen.values()):
        u = m["usage"]
        read, write = u.get("cache_read_input_tokens", 0), u.get("cache_creation_input_tokens", 0)
        context = u.get("input_tokens", 0) + read + write
        r = prices.rates(m.get("model"), catalogue)
        if r is None:
            st.unpriced = True
        else:
            st.cost += (
                u.get("input_tokens", 0) * r["input"]
                + u.get("output_tokens", 0) * r["output"]
                + read * r["read"]
                + write * r["write"]
            )
        if i == 0:
            st.first_context, st.model = context, m.get("model", "")
        st.peak_context = max(st.peak_context, context)
        st.output_tokens += u.get("output_tokens", 0)
    st.turns = len(seen)
    st.cost = round(st.cost, 4)
    return st


def transcripts(since: float, projects: Path = PROJECTS) -> list[Path]:
    """Top-level session files written since `since` (subagent files are inside their session)."""
    return sorted(p for p in projects.glob("*/*.jsonl") if p.stat().st_mtime >= since)


def is_ours(st: Stats, prompts: list[str]) -> bool:
    """A jk worker (its first message points at a brief) or the router session (its first
    message is one of the task prompts you pasted)."""
    first = st.first_prompt
    return "jk/briefs/" in first or any(p[:80] in first for p in prompts)


def run_plain(tasks: list[dict], cwd: Path, model: str, extra: list[str], out: Path) -> list[dict]:
    """The tasks one after the other in ONE headless session, so context carries over as it does
    in a general session. Nothing is switched off: the user's own Claude Code setup loads."""
    sid, answers = str(uuid.uuid4()), []
    for i, t in enumerate(tasks):
        cmd = ["claude", "-p", t["prompt"], "--model", model, "--output-format", "json", *extra]
        cmd += ["--session-id", sid] if i == 0 else ["--resume", sid]
        print(f"plain: {t['id']} …", file=sys.stderr)
        done = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
        try:
            result = json.loads(done.stdout).get("result", "")
        except ValueError:
            result = f"(no JSON output, exit {done.returncode}) {done.stderr[-300:]}"
        answers.append({"id": t["id"], "answer": result})
    (out / "plain.session").write_text(sid)
    return answers


def jk_profiles() -> list[str]:
    """Profile names as `jk ls` prints them (first column); nothing is assumed about them."""
    done = subprocess.run(["jk", "ls"], capture_output=True, text=True, check=False)
    return [ln.split()[0] for ln in done.stdout.splitlines() if ln.strip()]


def interactive() -> bool:
    return sys.stdin.isatty()


def ask(label: str, default: str | None = None) -> str:
    """One line of input, with a default shown in brackets; asked again until non-empty."""
    if not interactive():
        if default is not None:
            return default
        raise SystemExit(f"{label}: pass it as an argument (no terminal to ask on)")
    while True:
        shown = f" [{default}]" if default else ""
        value = input(f"{label}{shown}: ").strip() or (default or "")
        if value:
            return value


def pick(label: str, options: list[str], new: str | None = None) -> str:
    """A numbered menu; returns the option's text, or, with `new`, free text for the last entry."""
    if not options and not new:
        raise SystemExit(f"{label}: nothing to choose from")
    if not interactive():
        raise SystemExit(f"{label}: pass it as an argument (no terminal to ask on)")
    entries = [*options, *([new] if new else [])]
    for n, name in enumerate(entries, 1):
        print(f"{n:>3}  {name}")
    while True:
        answer = input(f"{label} (number): ").strip()
        if answer.isdigit() and 0 < int(answer) <= len(entries):
            choice = entries[int(answer) - 1]
            return ask("Name or path") if new and choice == new else choice


def choose_router(router: str | None) -> str:
    names = jk_profiles()
    if router:
        if names and router not in names:
            raise SystemExit(f"no jk profile {router!r}; jk ls has: {', '.join(names)}")
        return router
    if not names:
        raise SystemExit("jk ls lists no profiles; pass --router NAME")
    print("Your jk profiles:")
    return pick("Which one is your router", names)


def task_files() -> list[str]:
    return sorted(str(p) for p in EVALS.glob("*.yaml"))


def runs() -> list[str]:
    return sorted((str(p) for p in (EVALS / "runs").glob("*") if p.is_dir()), reverse=True)


def choose_tasks(value: str | None) -> Path:
    if value:
        return Path(value)
    found = task_files()
    print("Task files:")
    return Path(pick("Which tasks", found, new="another file…") if found else ask("Tasks file"))


def choose_run(value: str | None, make: bool) -> Path:
    """An existing run folder (to add the other arm to), or a new one."""
    if value:
        out = Path(value)
    else:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        fresh = str(EVALS / "runs" / stamp)
        existing = runs()
        if make and existing:
            print("Run folders (add this arm to one, or start a new one):")
            choice = pick("Which run", existing, new=f"new: {fresh}")
            out = Path(fresh if choice == f"new: {fresh}" else choice)
        elif make:
            out = Path(fresh)
        else:
            print("Run folders:")
            out = Path(pick("Which run", existing))
    if make:
        out.mkdir(parents=True, exist_ok=True)
    return out


def write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2))


def cmd_new(a) -> None:
    """Write a tasks file by answering questions."""
    EVALS.mkdir(parents=True, exist_ok=True)
    name = ask("File name", a.name or "tasks")
    path = EVALS / (name if name.endswith(".yaml") else f"{name}.yaml")
    print("Add tasks, one prompt each, in the order you would do them. Empty id to finish.")
    tasks = []
    while True:
        tid = input(f"id of task {len(tasks) + 1} (empty to finish): ").strip()
        if not tid:
            break
        tasks.append({"id": tid, "prompt": ask("  prompt")})
    if not tasks:
        raise SystemExit("no tasks entered; nothing written")
    y = YAML()
    with path.open("w") as f:
        y.dump(tasks, f)
    print(f"saved {path} ({len(tasks)} tasks)")


def cmd_plain(a) -> None:
    tasks = load_tasks(choose_tasks(a.tasks))
    cwd = Path(ask("Folder the tasks run in", a.cwd or str(Path.cwd()))).expanduser()
    if not cwd.is_dir():
        raise SystemExit(f"{cwd} is not a folder")
    model = ask("Model", a.model or PLAIN_MODEL)
    extra = a.claude_args or shlex.split(
        input("Extra claude flags (empty for none, e.g. --permission-mode acceptEdits): ")
        if interactive()
        else ""
    )
    out = choose_run(a.run_dir, make=True)
    since = time.time()
    answers = run_plain(tasks, cwd, model, extra, out)
    sid = (out / "plain.session").read_text()
    cat = prices.catalogue()
    stats = [s for p in transcripts(since) if p.stem == sid and (s := session_stats(p, cat))]
    write_json(
        out / "plain.json",
        {
            "arm": "plain",
            "model": model,
            "answers": answers,
            "sessions": [asdict(s) for s in stats],
        },
    )
    print(f"plain arm saved in {out}")


def cmd_jk(a) -> None:
    tasks = load_tasks(choose_tasks(a.tasks))
    router = choose_router(a.router)
    out = choose_run(a.run_dir, make=True)
    (out / "prompts.md").write_text(
        "\n\n".join(f"## {t['id']}\n\n{t['prompt']}" for t in tasks) + "\n"
    )
    print(f"\nRun the tasks through your router '{router}':")
    print(f"  1. Start it in a Herdr pane:  jk -p {router}")
    print(f"  2. Paste each prompt from {out / 'prompts.md'}, one after the other.")
    print("  3. Wait until every worker has reported back, and copy each final answer into")
    print(f"     {out / 'jk-answers.md'} under the task's heading.")
    print("Do not use other Claude sessions meanwhile: everything written from now on is counted.")
    since = time.time()
    input("Press Enter when all tasks are done: ")
    cat = prices.catalogue()
    prompts = [t["prompt"] for t in tasks]
    stats = [s for p in transcripts(since) if (s := session_stats(p, cat)) and is_ours(s, prompts)]
    write_json(
        out / "jk.json",
        {"arm": "jk", "router": router, "sessions": [asdict(s) for s in stats]},
    )
    print(f"{len(stats)} sessions counted; saved in {out}")


def report(run_dir: Path) -> str:
    arms = []
    for name in ("plain", "jk"):
        f = run_dir / f"{name}.json"
        if f.is_file():
            data = json.loads(f.read_text())
            arms.append((name, data, Arm(name, [Stats(**s) for s in data["sessions"]])))
    if not arms:
        raise SystemExit(f"{run_dir}: no plain.json or jk.json")
    rows = [
        ("sessions", "sessions"),
        ("turns", "turns"),
        ("cost (USD, list prices)", "cost"),
        ("output tokens", "output_tokens"),
        ("first-request context, median", "first_context_median"),
        ("peak context, largest session", "peak_context_max"),
    ]
    head = "| " + " | ".join(["", *(n for n, _, _ in arms)]) + " |"
    lines = ["# Plain session against jk\n", head, "|" + "---|" * (len(arms) + 1)]
    totals = [arm.total() for _, _, arm in arms]
    for label, key in rows:
        lines.append("| " + " | ".join([label, *(str(t[key]) for t in totals)]) + " |")
    if any(t["unpriced"] for t in totals):
        lines.append("\nA model was missing from the price catalogue: its cost counts as 0.")
    lines += [
        "",
        "## Quality (fill in: 1 poor, 3 fine, 5 excellent, and why)",
        "",
        "| task | plain | jk |",
        "|---|---|---|",
    ]
    ids = [a["id"] for _, d, _ in arms for a in d.get("answers", [])] or ["(see prompts.md)"]
    for tid in dict.fromkeys(ids):
        lines.append(f"| {tid} |  |  |")
    return "\n".join(lines) + "\n"


def cmd_report(a) -> None:
    out = choose_run(a.run_dir, make=False)
    text = report(out)
    (out / "compare.md").write_text(text)
    print(text)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m jk.compare", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new", help="write a tasks file by answering questions")
    n.add_argument("name", nargs="?")
    n.set_defaults(fn=cmd_new)
    for name, fn, hlp in (
        ("plain", cmd_plain, "run the plain arm"),
        ("jk", cmd_jk, "measure the jk arm"),
    ):
        p = sub.add_parser(name, help=hlp)
        p.add_argument("tasks", nargs="?", help="tasks YAML; asked for when left out")
        p.add_argument("--run-dir", help="a run folder; asked for when left out")
        p.set_defaults(fn=fn)
        if name == "plain":
            p.add_argument("--cwd", help="folder the tasks run in; asked for when left out")
            p.add_argument("--model", help=f"default {PLAIN_MODEL}")
            p.add_argument(
                "--claude-args",
                nargs=argparse.REMAINDER,
                default=[],
                help="extra flags for claude, e.g. --permission-mode plan",
            )
        else:
            p.add_argument("--router", help="the profile that routes; asked for when left out")
    r = sub.add_parser("report", help="the side-by-side table")
    r.add_argument("run_dir", nargs="?", help="a run folder; asked for when left out")
    r.set_defaults(fn=cmd_report)
    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
