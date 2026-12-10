"""Context size as Claude Code reports it: /context is answered locally, no turn, no cost."""

import json
import re

from jk import JkError

PROBE = ["-p", "/context", "--output-format", "json"]
_UNITS = {"": 1, "k": 1_000, "m": 1_000_000}


def parse(stdout: str) -> int:
    result = json.loads(stdout).get("result", "")
    match = re.search(r"\*\*Tokens:\*\*\s*([\d.]+)\s*([km]?)", result, re.IGNORECASE)
    if not match:
        raise JkError("no token count in Claude Code's /context report")
    return round(float(match.group(1)) * _UNITS[match.group(2).lower()])
