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


# -- names: the only place that decides what herdr shows. Another orchestrator replaces these.
TITLE_MAX = 40


def workspace_title(text: str) -> str:
    """A workspace name from the router's words: one line, trimmed to TITLE_MAX."""
    title = " ".join(text.split())
    return title if len(title) <= TITLE_MAX else title[: TITLE_MAX - 1].rstrip() + "…"


def tab_label(focus: str, number: int) -> str:
    """What a tab says: the focus of the work (the title, else the brief's first line), and the instance number from the second one on."""
    text = workspace_title(focus.strip().splitlines()[0] if focus.strip() else "work")
    return f"{text} {number}" if number > 1 else text


def rename_workspace(workspace: str, text: str) -> None:
    call("workspace", "rename", workspace, workspace_title(text))
