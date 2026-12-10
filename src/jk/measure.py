"""Measure a profile's context size with a real session, price it at the model's list price,
and store both in profile.yaml.

How a session reports its size is the adapter's business (`probe`, `parse_probe`); this
module only runs it and records the number."""

import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from ruamel.yaml.comments import CommentedMap

from jk import JkError, config, prices
from jk.adapters import get_adapter
from jk.profile import FILE, load, yaml_rt


def measure(agent: str, name: str, provider: str | None = None) -> int:
    """Start the profile's agent with it, and return the tokens the agent reports."""
    profile = load(name, agent=agent, provider=provider)
    agent = profile.agent
    adapter = get_adapter(agent)
    cmd = adapter.command(profile) + adapter.probe
    try:
        done = subprocess.run(
            cmd,
            cwd=profile.cwd,
            capture_output=True,
            text=True,
            timeout=config.get("measure.timeout"),
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise JkError(f"{agent} did not run: {e}") from e
    if done.returncode != 0:
        tail = (done.stderr or done.stdout).strip().splitlines()[-1:] or ["no output"]
        raise JkError(f"{agent} exited with {done.returncode}: {tail[0]}")
    return adapter.parse_probe(done.stdout)


def cost(model: str | None, tokens: int, catalogue: dict) -> dict | None:
    """The `cost` mapping: list prices in $ per 1M tokens and a 100-turn session in $;
    None when the catalogue does not price the model."""
    r = prices.rates(model, catalogue)
    if r is None:
        return None
    per_m = {
        k: round(r[v] * 1e6, 6)
        for k, v in (
            ("input", "input"),
            ("output", "output"),
            ("cache_read", "read"),
            ("cache_write", "write"),
        )
    }
    turns = round(prices.session(tokens, r), 4)
    return {**per_m, "turns_100": turns}


def store(folder: Path, tokens: int, when: datetime, priced: dict | None = None) -> None:
    """Write `context` (and `cost`, or drop a stale one) into profile.yaml, keeping every
    other line and comment. When it was measured is only a comment: nothing reads it."""
    file = folder / FILE
    y = yaml_rt()
    doc = y.load(file.read_text()) or {}
    stamp = f"{when:%Y-%m-%d %H:%M} UTC"
    doc["context"] = CommentedMap(tokens=tokens)
    doc["context"].yaml_add_eol_comment(f"measured {stamp}", "tokens")
    if priced:
        doc["cost"] = CommentedMap(priced)
        doc["cost"].yaml_add_eol_comment(f"$ per {prices.TURNS} turns, priced {stamp}", "turns_100")
    else:
        doc.pop("cost", None)
    with file.open("w") as f:
        y.dump(doc, f)


def measure_all(
    profiles: list[tuple[str, str, str]],
) -> list[tuple[str, str, str, int | None, float | None, str | None]]:
    """Measure every (agent, name) in parallel, price them, then store the results:
    (agent, name, tokens, 100-turn cost, error)."""

    def run(pair):
        try:
            return (*pair, measure(*pair), None)
        except JkError as e:
            return (*pair, None, str(e))

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(run, profiles))
    now = datetime.now(UTC).replace(microsecond=0)
    catalogue = prices.catalogue() if any(r[3] is not None for r in results) else {}
    out = []
    for agent, name, provider, tokens, error in results:
        priced = None
        if tokens is not None:
            profile = load(name, agent=agent, provider=provider)
            priced = cost(profile.options.get("model"), tokens, catalogue)
            store(profile.path, tokens, now, priced)
        out.append((agent, name, provider, tokens, priced["turns_100"] if priced else None, error))
    return out
