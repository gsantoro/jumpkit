"""Context size as Claude Code reports it: /context is answered locally, no turn, no cost.

The `**Tokens:**` line leaves out the deferred tools, which a session can still load and pay for,
so the `System tools (deferred)` row is added to it."""

import json
import re

from jk import JkError

PROBE = ["-p", "/context", "--output-format", "json"]
_UNITS = {"": 1, "k": 1_000, "m": 1_000_000}
_DEFERRED = re.compile(
    r"\|\s*System tools \(deferred\)\s*\|\s*([\d.]+)\s*([km]?)\s*\|", re.IGNORECASE
)


def _tokens(number: str, unit: str) -> int:
    return round(float(number) * _UNITS[unit.lower()])


def parse(stdout: str) -> int:
    result = json.loads(stdout).get("result", "")
    match = re.search(r"\*\*Tokens:\*\*\s*([\d.]+)\s*([km]?)", result, re.IGNORECASE)
    if not match:
        raise JkError("no token count in Claude Code's /context report")
    deferred = _DEFERRED.search(result)
    return _tokens(*match.groups()) + (_tokens(*deferred.groups()) if deferred else 0)
