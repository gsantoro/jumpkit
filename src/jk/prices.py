"""Model list prices from one public catalogue (config: prices.url, OpenRouter's model list by
default: Claude, OpenAI and OpenRouter models, with cache rates), cached for a day, and what a
profile's context costs over a session."""

import json
import re
import time
import urllib.request

from jk import config

TURNS = 100
TOKENS_A_TURN = (
    150  # ten lines said or answered, about fifteen tokens a line (jumpkit v1's yardstick)
)


def _cache_file():
    return config.cache_dir() / "prices.json"


def _fetch() -> dict[str, dict]:
    """{model id: pricing} from the catalogue; {} when it cannot be reached."""
    req = urllib.request.Request(config.get("prices.url"), headers={"User-Agent": "jk"})
    try:
        with urllib.request.urlopen(req, timeout=5) as res:
            data = json.load(res).get("data") or []
    except (OSError, ValueError):
        return {}
    return {m["id"]: m["pricing"] for m in data if isinstance(m, dict) and m.get("pricing")}


def catalogue() -> dict[str, dict]:
    """The cached catalogue, refreshed when older than prices.max_age_hours; a stale copy
    beats none when the network is down."""
    file = _cache_file()
    fresh = (
        file.is_file()
        and time.time() - file.stat().st_mtime < config.get("prices.max_age_hours") * 3600
    )
    if not fresh and (fetched := _fetch()):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(fetched))
        return fetched
    try:
        return json.loads(file.read_text())
    except (OSError, ValueError):
        return {}


def candidates(model: str) -> list[str]:
    """Catalogue ids a profile's model may be: as written, without pi's provider prefix,
    and Claude Code's `claude-sonnet-5-5` as `anthropic/claude-sonnet-5.5`."""
    m = model.split("[", 1)[0].strip()  # claude-sonnet-5-5[1m]
    m = re.sub(r":(off|minimal|low|medium|high|xhigh)$", "", m)  # pi's :<thinking> suffix
    bare = (
        m.split("/", 1)[1]
        if m.count("/") >= 2 or m.startswith(("openrouter/", "anthropic/", "openai/"))
        else m
    )
    out = [m, bare]
    if bare.startswith("claude-"):
        out.append("anthropic/" + re.sub(r"-(\d+)-(\d+)$", r"-\1.\2", bare))
    if bare.startswith(("gpt-", "o1", "o3", "o4", "codex")):
        out.append("openai/" + bare)
    return list(dict.fromkeys(out))


def rates(model: str | None, prices: dict[str, dict]) -> dict[str, float] | None:
    """Dollars per token: input, output, cache read, cache write; None when unpriced."""
    if not model:
        return None
    pricing = next((prices[c] for c in candidates(model) if c in prices), None)
    if pricing is None:
        return None
    try:
        p_in, p_out = float(pricing["prompt"]), float(pricing["completion"])
        read = float(pricing.get("input_cache_read") or p_in)
        # no cache-write rate: the provider caches for free, so writing costs plain input
        write = float(pricing.get("input_cache_write") or p_in)
    except (KeyError, TypeError, ValueError):
        return None
    return {"input": p_in, "output": p_out, "read": read, "write": write}


def session(context: int, r: dict[str, float], turns: int = TURNS) -> float:
    """Dollars for `turns` turns opening with `context` tokens: the context is written to the
    cache once, then read back every turn while each turn's words are written and answered.
    shortcut: ignores long-context price tiers (contexts here are far below them)."""
    total = context * r["write"]
    prefix = context
    for _ in range(turns):
        total += prefix * r["read"] + TOKENS_A_TURN * r["write"] + TOKENS_A_TURN * r["output"]
        prefix += TOKENS_A_TURN * 2  # what was said and answered joins the next prefix
    return total
