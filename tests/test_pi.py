import json
from pathlib import Path

import pytest

from jk import JkError
from jk.adapters.pi import PiAdapter
from jk.adapters.pi import measure as pi_measure
from jk.adapters.pi.packages import skill_roots
from jk.profile import Profile

BASE = ["pi", "--no-skills", "--no-context-files", "--no-mcp"]
NEVER = {"--no-extensions", "-a", "-na", "--approve", "--no-approve"}


def profile(skills=(), prompt=None, **options) -> Profile:
    return Profile(
        "w",
        Path("/p/w"),
        agent="pi",
        skills=tuple(map(Path, skills)),
        prompt=prompt,
        options=options,
    )


@pytest.mark.parametrize(
    "p, argv",
    [
        (profile(), BASE),
        (
            profile(skills=["/s/a", "/s/b"]),
            [
                "pi",
                "--no-skills",
                "--skill",
                "/s/a",
                "--skill",
                "/s/b",
                "--no-context-files",
                "--no-mcp",
            ],
        ),
        (
            profile(prompt=Path("/p/w/AGENTS.md")),
            [*BASE, "--append-system-prompt", "/p/w/AGENTS.md"],
        ),
        (profile(model="a/b:low"), [*BASE, "--model", "a/b:low"]),
        (profile(effort="medium"), [*BASE, "--thinking", "medium"]),
        (profile(tools=["read", "bash"]), [*BASE, "--tools", "read,bash"]),
        (profile(tools=[]), [*BASE, "--no-tools"]),
    ],
)
def test_argv(p, argv):
    cmd = PiAdapter().command(p)
    assert cmd == argv and not NEVER & set(cmd)


def test_probe_parse():
    out = "\n".join(
        json.dumps(e)
        for e in [
            {"type": "agent_start"},
            {"type": "message_end", "message": {"usage": None}},
            {"type": "message_end", "message": {"usage": {"input": 2200, "cacheRead": 40}}},
        ]
    )
    assert pi_measure.parse("noise\n" + out) == 2240
    with pytest.raises(JkError, match="no token usage"):
        pi_measure.parse("{}")


def test_skill_roots(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a/package.json").write_text(json.dumps({"pi": {"skills": ["./x", "y/*", "!z"]}}))
    (tmp_path / "a/y/1").mkdir(parents=True)
    assert skill_roots(tmp_path / "a") == [tmp_path / "a/x", tmp_path / "a/y/1"]
    (tmp_path / "b/skills").mkdir(parents=True)
    assert skill_roots(tmp_path / "b") == [tmp_path / "b/skills"]
    (tmp_path / "c").mkdir()
    assert skill_roots(tmp_path / "c") == [tmp_path / "c"]


def test_nothing_to_choose_or_validate():
    assert PiAdapter().choices(Path("/")) == []
    PiAdapter().validate(profile())
