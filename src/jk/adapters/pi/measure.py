"""Context size as pi reports it: usage only exists after a turn, so the smallest turn."""

import json

from jk import JkError

PROBE = ["--mode", "json", "--no-session", "-p", "Reply with only: ok"]


def parse(stdout: str) -> int:
    """Input tokens (cached or not) of the first response that reports usage."""
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") != "message_end":
            continue
        usage = (event.get("message") or {}).get("usage")
        if usage:
            return sum(int(usage.get(k) or 0) for k in ("input", "cacheRead", "cacheWrite"))
    raise JkError("pi reported no token usage")
