import json
import os
import stat
from pathlib import Path

import pytest
from conftest import claude_json, install_plugin, make_skill

from jk import JkError
from jk.adapters.claude import ClaudeAdapter, session
from jk.adapters.claude import measure as claude_measure
from jk.adapters.claude import skills as claude_skills
from jk.profile import Profile


def run(root, cwd=None, skills=(), prompt=None, path=None, overridden=False, **options):
    (path or root / "pdir").mkdir(exist_ok=True)
    p = Profile(
        "w",
        path or root / "pdir",
        agent="claude",
        skills=tuple(skills),
        prompt=prompt,
        cwd=cwd or root / "cwd",
        options=options,
        overridden=overridden,
    )
    return ClaudeAdapter().command(p)


def folder(root) -> Path:
    """The profile's shared session folder."""
    return root / "pdir/.jk"


def runs(root) -> list[str]:
    return sorted(p.name for p in folder(root).glob(".run-*"))


def settings(root) -> dict:
    return json.loads((folder(root) / "settings.json").read_text())


def test_minimal_argv(root):
    cmd = run(root)
    s = folder(root)
    assert cmd == [
        "claude",
        "--add-dir",
        str(s),
        "--settings",
        f"{s}/settings.json",
        "--strict-mcp-config",
    ]


def test_full_argv(root):
    claude_json(root, {"mcpServers": {"c7": {"command": "npx"}}})
    cmd = run(
        root, prompt=root / "AGENTS.md", model="opus", effort="medium", tools=["Bash"], mcp=["c7"]
    )
    s = folder(root)
    assert cmd == [
        "claude",
        "--add-dir",
        str(s),
        "--tools",
        "Bash",
        "--mcp-config",
        f"{s}/mcp.json",
        "--settings",
        f"{s}/settings.json",
        "--strict-mcp-config",
        "--append-system-prompt-file",
        f"{root}/AGENTS.md",
        "--model",
        "opus",
        "--effort",
        "medium",
    ]


def test_tools(root):
    s = make_skill(root / "skills-a/x")
    cmd = run(root, skills=(s,), tools=["Read"])
    assert cmd[cmd.index("--tools") + 1] == "Read,Skill"  # skills need the Skill tool
    cmd = run(root, tools=[])
    assert cmd[cmd.index("--tools") + 1] == ""


def test_skills_linked_under_their_own_names(root):
    a = make_skill(root / "skills-a/example-skill")
    b = make_skill(root / "home/.pi/agent/git/x/tdd")
    run(root, skills=(a, b))
    links = folder(root) / ".claude/skills"
    assert sorted(p.name for p in links.iterdir()) == ["example-skill", "tdd"]
    assert (links / "tdd").readlink() == b


def test_plugin_skills_keep_their_prefix(root):
    plugin = install_plugin(root, "review-tools@m", "pr-review")
    native = make_skill(root / "home/.claude/skills/pr-review")  # bare name: no clash
    cmd = run(root, skills=(plugin / "skills/pr-review",))
    p = folder(root) / "plugins/review-tools"
    assert cmd[cmd.index("--plugin-dir") + 1] == str(p)
    assert json.loads((p / ".claude-plugin/plugin.json").read_text()) == {"name": "review-tools"}
    assert (p / "skills/pr-review").readlink() == plugin / "skills/pr-review"
    assert not (p / "agents").exists()  # no agents unless the profile lists them
    assert not any((folder(root) / ".claude/skills").iterdir())
    assert settings(root)["skillOverrides"] == {native.name: "off"}


def test_only_listed_plugin_agents(root):
    plugin = install_plugin(root, "review-tools@m")
    (plugin / "agents").mkdir()
    for a in ("pr-reviewer", "code-reviewer"):
        (plugin / f"agents/{a}.md").write_text("x")
    cmd = run(root, agents=["review-tools:pr-reviewer"])
    p = folder(root) / "plugins/review-tools"
    assert cmd[cmd.index("--plugin-dir") + 1] == str(p)
    assert [f.name for f in (p / "agents").iterdir()] == ["pr-reviewer.md"]
    assert not (p / "agents/pr-reviewer.md").is_symlink()
    with pytest.raises(JkError, match="not found: review-tools:ghost, nope"):
        run(root, agents=["review-tools:ghost", "nope"])


def test_settings_turn_off_everything_native(root):
    make_skill(root / "home/.claude/skills/user-skill")
    keep = make_skill(root / "home/.claude/skills/keep")
    cmds = root / "home/.claude/commands/opsx"
    cmds.mkdir(parents=True)
    (cmds / "apply.md").write_text("x")
    make_skill(root / "repo/.claude/skills/repo-skill")
    make_skill(root / "repo/sub/.claude/skills/nested")
    install_plugin(root, "notes@m", "k")
    run(root, cwd=root / "repo/sub", skills=(keep,))
    s = settings(root)
    assert s["skillOverrides"] == {
        n: "off" for n in ["nested", "opsx:apply", "repo-skill", "user-skill"]
    }
    assert s["enabledPlugins"] == {"notes@m": False}
    assert s["disableBundledSkills"] is True and s["syncClaudeAiSkills"] is False
    assert s["claudeMdExcludes"] == ["**/*"]
    assert s["deniedMcpServers"] == [
        {"serverName": n} for n in ["claude-in-chrome", "computer-use"]
    ]


def test_skill_name_clashes(root):
    a, b = make_skill(root / "skills-a/x"), make_skill(root / "skills-b/x")
    with pytest.raises(JkError, match=f"two skills named x: {a} and {b}"):
        run(root, skills=(a, b))
    native = make_skill(root / "home/.claude/skills/review")
    other = make_skill(root / "elsewhere/review")
    with pytest.raises(JkError, match=f"same name as {native}"):
        run(root, skills=(other,))


def test_own_settings_merged_under_jk_keys(root):
    keep = make_skill(root / "home/.claude/skills/keep")
    make_skill(root / "home/.claude/skills/drop")
    pdir = root / "pdir"
    pdir.mkdir()
    (pdir / "claude.json").write_text(
        json.dumps(
            {
                "remoteControlAtStartup": False,
                "skillOverrides": {"keep": "name-only", "drop": "on"},
                "disableBundledSkills": False,
            }
        )
    )
    run(root, skills=(keep,), settings="claude.json")
    s = settings(root)
    assert s["remoteControlAtStartup"] is False and s["disableBundledSkills"] is True
    assert s["skillOverrides"] == {"keep": "name-only", "drop": "off"}


@pytest.mark.parametrize(
    "text, err",
    [(None, "is not a file"), ("{no", "not valid JSON"), ("[1]", "must be a JSON object")],
)
def test_own_settings_errors(root, text, err):
    (root / "pdir").mkdir()
    if text is not None:
        (root / "pdir/claude.json").write_text(text)
    with pytest.raises(JkError, match=err):
        run(root, settings="claude.json")


def test_mcp_precedence_and_file_mode(root):
    cwd = root / "cwd"
    claude_json(
        root,
        {
            "mcpServers": {"a": {"n": "user"}, "b": {"n": "user"}, "c": {"n": "user"}},
            "projects": {str(cwd): {"mcpServers": {"a": {"n": "local"}}}},
        },
    )
    (cwd / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"a": {"n": "x"}, "b": {"n": "mcpjson"}}})
    )
    plugin = install_plugin(root, "p@m")
    (plugin / ".mcp.json").write_text(json.dumps({"d": {"cmd": "${CLAUDE_PLUGIN_ROOT}/srv"}}))
    run(root, mcp=["a", "b", "c", "d"])
    f = folder(root) / "mcp.json"
    assert json.loads(f.read_text())["mcpServers"] == {
        "a": {"n": "local"},
        "b": {"n": "mcpjson"},
        "c": {"n": "user"},
        "d": {"cmd": f"{plugin}/srv"},
    }
    assert stat.S_IMODE(f.stat().st_mode) == 0o600


def test_mcp_unknown_writes_nothing(root):
    claude_json(root, {"mcpServers": {"a": {}}})
    with pytest.raises(JkError, match="MCP server\\(s\\) not found: g1, g2"):
        run(root, mcp=["a", "g1", "g2"])
    assert not (root / "cache/jk/claude/w").exists()


def test_mcp_disabled_for_project_warns(root, capsys):
    claude_json(
        root,
        {"mcpServers": {"a": {}}, "projects": {str(root / "cwd"): {"disabledMcpServers": ["a"]}}},
    )
    run(root, mcp=["a"])
    assert "a disabled for" in capsys.readouterr().err


def test_connectors_deny_everything_else(root):
    cwd = root / "cwd"
    claude_json(
        root,
        {
            "mcpServers": {"context7": {}, "nocodb": {}},
            "projects": {str(cwd): {"mcpServers": {"massive": {}}}},
            "claudeAiMcpEverConnected": ["claude.ai Gmail", "claude.ai Google Drive"],
        },
    )
    (cwd / ".mcp.json").write_text(json.dumps({"mcpServers": {"qmd": {}}}))
    cmd = run(root, mcp=["context7"], connectors=["Gmail"])
    assert "--strict-mcp-config" not in cmd and "--mcp-config" in cmd
    assert settings(root)["deniedMcpServers"] == [
        {"serverName": n}
        for n in [
            "claude-in-chrome",
            "claude.ai Google Drive",
            "computer-use",
            "massive",
            "nocodb",
            "qmd",
        ]
    ]


def test_unknown_connector(root):
    claude_json(root, {"claudeAiMcpEverConnected": ["claude.ai Gmail"]})
    with pytest.raises(JkError, match="connector\\(s\\) not found: Slack \\(known: Gmail\\)"):
        run(root, connectors=["Slack"])


def test_every_run_shares_the_profile_folder(root, monkeypatch):
    first = run(root)
    settings_file = folder(root) / "settings.json"
    made = settings_file.stat().st_ino
    assert run(root) == first and settings_file.stat().st_ino == made  # left as it was
    assert run(root, tools=["Bash"])[2] == first[2]  # --tools is a flag, not a file
    assert (folder(root) / ".gitignore").read_text() == "*\n"
    # an overridden run with other files gets its own folder; the shared one is untouched
    make_skill(root / "skills/extra")
    mine = run(root, skills=[root / "skills/extra"], overridden=True)
    assert mine[2] == str(folder(root) / f".run-{os.getpid()}")
    assert (
        settings_file.stat().st_ino == made and not (folder(root) / ".claude/skills/extra").exists()
    )
    assert (Path(mine[2]) / ".claude/skills/extra").is_symlink()
    # an overridden run with the same files uses the shared one
    assert run(root, overridden=True)[2] == first[2]
    # the profile changed: rewritten in place, same path; the ended run's folder goes
    monkeypatch.setattr(session, "_alive", lambda pid: False)
    assert run(root, skills=[root / "skills/extra"])[2] == first[2]
    assert (folder(root) / ".claude/skills/extra").is_symlink() and runs(root) == []


def test_a_failed_build_leaves_nothing(root):
    with pytest.raises(JkError):
        run(root, agents=["nope:x"])
    assert not list(folder(root).glob(".build-*")) and not (folder(root) / "settings.json").exists()


def test_probe_parse():
    assert claude_measure.parse(json.dumps({"result": "**Tokens:** 36.5k / 1m (4%)"})) == 36500
    assert claude_measure.parse(json.dumps({"result": "**Tokens:** 812 / 1m"})) == 812
    deferred = "**Tokens:** 14.5k / 1m\n| System tools (deferred) | 13.9k | 1.4% |"
    assert claude_measure.parse(json.dumps({"result": deferred})) == 28400
    assert claude_measure.parse(json.dumps({"result": "**Tokens:** 1.2m / 1m"})) == 1_200_000
    with pytest.raises(JkError, match="no token count"):
        claude_measure.parse(json.dumps({"result": "nothing"}))


def test_validate_and_choices(root):
    (root / "cwd/.mcp.json").write_text(json.dumps({"mcpServers": {"qmd": {}}}))
    claude_json(root, {"mcpServers": {"a": {}}, "claudeAiMcpEverConnected": ["claude.ai Gmail"]})
    adapter = ClaudeAdapter()
    ok = Profile(
        "w", root, agent="claude", cwd=root / "cwd", options={"mcp": ["a"], "connectors": ["Gmail"]}
    )
    adapter.validate(ok)
    assert not (root / "cache/jk/claude").exists()
    with pytest.raises(JkError, match="ghost"):
        adapter.validate(
            Profile("w", root, agent="claude", cwd=root / "cwd", options={"mcp": ["ghost"]})
        )
    assert adapter.choices(root / "cwd") == [
        ("mcp", "Claude Code MCP servers:", ["a", "qmd"]),
        ("connectors", "claude.ai connectors:", ["Gmail"]),
    ]


# ------------------------------------------------------- declared plugin skills


def _names(skills):
    return sorted((s.origin, s.name) for s in skills)


def test_plugin_skills_declared_in_the_plugin_root(root):
    plugin = install_plugin(root, "frames@m", declare={"skills": ["./one", "./two"]})
    make_skill(plugin / "one")
    make_skill(plugin / "two")
    make_skill(plugin / "undeclared")
    assert _names(claude_skills.installed_skills()) == [("frames", "one"), ("frames", "two")]


def test_plugin_skills_default_folder_without_a_declaration(root):
    install_plugin(root, "notes@m", "k")
    assert _names(claude_skills.installed_skills()) == [("notes", "k")]


def test_plugin_skills_declared_folder_adds_to_the_default(root):
    plugin = install_plugin(root, "mix@m", "base", declare={"skills": "./extra"})
    make_skill(plugin / "extra/more")
    make_skill(plugin / "extra/base")  # a second skill of the same name is its own path
    assert _names(claude_skills.installed_skills()) == [
        ("mix", "base"),
        ("mix", "base"),
        ("mix", "more"),
    ]


def test_plugin_skills_declared_outside_the_plugin_are_ignored(root):
    install_plugin(root, "out@m", declare={"skills": ["../evil", "/etc"]})
    make_skill(root / "plugins/evil")
    assert claude_skills.installed_skills() == []


def test_plugin_agents_declared_file(root):
    plugin = install_plugin(root, "ag@m", declare={"agents": ["./reviewer.md"]})
    (plugin / "reviewer.md").write_text("x")
    assert claude_skills.plugin_agents(["ag:reviewer"]) == {"ag:reviewer": plugin / "reviewer.md"}
