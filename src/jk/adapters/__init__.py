"""Agent adapters. Each agent has a package here holding everything that knows its files,
flags and output; the core only talks to it through `Adapter`."""

from pathlib import Path
from typing import Protocol

from jk import JkError
from jk.adapters.claude import ClaudeAdapter
from jk.adapters.pi import PiAdapter
from jk.profile import Profile
from jk.skills import Skill


class Adapter(Protocol):
    name: str  # also its harness folder and the -H value
    binary: str
    # keys its profiles accept besides the shared ones (description, cwd, skills, context),
    # str or list of str; profile.options holds them and command() maps them to flags
    schema: dict[str, type]
    user_skill_roots: tuple[str, ...]  # where the agent looks for the user's skills
    project_skill_roots: tuple[str, ...]  # the same, relative to the working directory
    probe: list[str]  # appended to command(): the session reports its context size and exits
    reset: str  # typed into a running session to start a new one (`jk send --fresh`)
    quit: str  # typed into a running session to end it (`jk close`)

    def command(self, profile: Profile) -> list[str]:
        """The argv that starts a session with exactly the profile's setup."""

    def validate(self, profile: Profile) -> None:
        """Raise JkError for anything in the profile's section that does not resolve."""

    def parse_probe(self, stdout: str) -> int:
        """The token count in the probe's output."""

    def installed_skills(self) -> list[Skill]:
        """Skills the agent installs its own way (plugins, packages), for the catalog."""

    def choices(self, cwd: Path) -> list[tuple[str, str, list[str]]]:
        """(key, question, options) for list keys `jk new` can offer."""


# order matters: the skill catalog searches the adapters' roots and skills in this order
ADAPTERS: dict[str, Adapter] = {"claude": ClaudeAdapter(), "pi": PiAdapter()}


def get_adapter(name: str) -> Adapter:
    try:
        return ADAPTERS[name]
    except KeyError:
        raise JkError(f"no adapter for {name}; available: {', '.join(sorted(ADAPTERS))}") from None
