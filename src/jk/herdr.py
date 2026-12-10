"""The herdr CLI, which `jk send` uses to find, start and prompt agents. The installed binary
is the authority on syntax (`herdr --skill`); its control commands print JSON."""

import json
import subprocess

from jk import JkError


class HerdrError(JkError):
    def __init__(self, code: str, message: str):
        super().__init__(f"herdr: {message}")
        self.code = code


def run(*args: str) -> str:
    """stdout of `herdr ARGS`; a failure raises HerdrError with Herdr's error code."""
    try:
        proc = subprocess.run(["herdr", *args], capture_output=True, text=True, check=False)
    except FileNotFoundError:
        raise JkError("herdr not found on PATH") from None
    if proc.returncode:
        for text in (proc.stderr, proc.stdout):  # the JSON error is on stderr, or stdout for some
            try:
                err = json.loads(text)["error"]
                code, message = err["code"], err["message"]
            except (ValueError, KeyError, TypeError):
                continue
            raise HerdrError(code, message)
        raise HerdrError("error", (proc.stderr or proc.stdout).strip() or f"exit {proc.returncode}")
    return proc.stdout


def call(*args: str) -> dict:
    """The `result` of a command that prints JSON; {} for one that prints nothing (pane run)."""
    out = run(*args)
    return (json.loads(out).get("result") or {}) if out.strip() else {}


def agent(target: str) -> dict | None:
    """The live agent a name or pane id points at, or None when there is none."""
    try:
        return call("agent", "get", target)["agent"]
    except HerdrError as e:
        if e.code == "agent_not_found":
            return None
        raise
