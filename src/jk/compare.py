"""Compare the same tasks done two ways, side by side: one plain Claude Code session with
everything loaded, against jk (a router profile you choose, and the workers it sends to).

Costs come from the Claude Code transcripts (~/.claude/projects/*/*.jsonl), priced with jk's own
price catalogue, so both arms are counted the same way. Quality is yours to judge: the report
writes the answers next to each other and a blank score sheet.

    python -m jk.compare plain TASKS.yaml --cwd DIR       # runs the plain arm headless
    python -m jk.compare jk TASKS.yaml [--router NAME]    # you run the router arm, it measures
    python -m jk.compare report RUN_DIR                   # the side-by-side table
"""

import argparse
import json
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


def choose_router(router: str | None) -> str:
    names = jk_profiles()
    if router:
        if names and router not in names:
            raise SystemExit(f"no jk profile {router!r}; jk ls has: {', '.join(names)}")
        return router
    if not names or not sys.stdin.isatty():
        raise SystemExit("pass --router NAME (jk ls lists the profiles)")
    for n, name in enumerate(names, 1):
        print(f"{n:>3}  {name}")
    pick = input("Which profile is your router (number or name)? ").strip()
    return names[int(pick) - 1] if pick.isdigit() and 0 < int(pick) <= len(names) else pick


def write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2))


def cmd_plain(a) -> None:
    tasks = load_tasks(Path(a.tasks))
    out = _run_dir(a)
    since = time.time()
    answers = run_plain(tasks, Path(a.cwd), a.model, a.claude_args, out)
    sid = (out / "plain.session").read_text()
    cat = prices.catalogue()
    stats = [s for p in transcripts(since) if p.stem == sid and (s := session_stats(p, cat))]
    write_json(
        out / "plain.json",
        {
            "arm": "plain",
            "model": a.model,
            "answers": answers,
            "sessions": [asdict(s) for s in stats],
        },
    )
    print(f"plain arm saved in {out}")


def cmd_jk(a) -> None:
    tasks = load_tasks(Path(a.tasks))
    router = choose_router(a.router)
    out = _run_dir(a)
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
        out / "jk.json", {"arm": "jk", "router": router, "sessions": [asdict(s) for s in stats]}
    )
    print(f"{len(stats)} sessions counted; saved in {out}")


def _run_dir(a) -> Path:
    if a.run_dir:
        out = Path(a.run_dir)
    else:
        out = Path("evals/runs") / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out.mkdir(parents=True, exist_ok=True)
    return out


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
    out = Path(a.run_dir)
    text = report(out)
    (out / "compare.md").write_text(text)
    print(text)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m jk.compare", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn, hlp in (
        ("plain", cmd_plain, "run the plain arm"),
        ("jk", cmd_jk, "measure the jk arm"),
    ):
        p = sub.add_parser(name, help=hlp)
        p.add_argument("tasks")
        p.add_argument("--run-dir")
        p.set_defaults(fn=fn)
        if name == "plain":
            p.add_argument("--cwd", default=".")
            p.add_argument("--model", default=PLAIN_MODEL)
            p.add_argument(
                "--claude-args",
                nargs=argparse.REMAINDER,
                default=[],
                help="extra flags for claude, e.g. --permission-mode plan",
            )
        else:
            p.add_argument("--router", help="the profile that routes; asked for when left out")
    r = sub.add_parser("report", help="the side-by-side table")
    r.add_argument("run_dir")
    r.set_defaults(fn=cmd_report)
    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
