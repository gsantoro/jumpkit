"""jk: launch an agent with one profile."""

import json
from pathlib import Path


class JkError(Exception):
    """An error shown to the user as one line, exit code 1."""


def read_json(path: Path) -> dict:
    """A JSON object from a file an agent owns, or {} when it is missing or unreadable:
    a missing agent config narrows what jk finds, it never stops jk."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}
