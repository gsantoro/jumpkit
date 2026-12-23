"""The CLI from the outside: every command through cli.main, against a fake home."""

import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import (
    PYTHON,
    Answer,
    claude_json,
    install_plugin,
    make_profile,
    make_skill,
    write_config,
)
from ruamel.yaml import YAML

from jk import cli, config, measure
from jk.profile import Profile


def read_yaml(path):
    return YAML(typ="safe", pure=True).load(path.read_text())


@pytest.fixture
def writer(root):
    """pi/writer with one skill and a prompt; claude/writer with tools."""
    s = make_skill(root / "skills-a/example-skill")
    pi = make_profile(root, "writer", "skills: [example-skill]", prompt="hi")
    claude = make_profile(
        root, "writer", "tools: [Bash]\nskills: [example-skill]", prompt="hi", agent="claude"
    )
    return s, pi, claude


class FakeProc:
    def __init__(self, calls, cmd, cwd, env):
        calls.append((cmd, cwd, env))
        self.pid = 4242

    def wait(self):
        return 0


@pytest.fixture
def started(monkeypatch):
    """Agent starts are recorded instead of run."""
    calls = []
    monkeypatch.setattr(
        cli.subprocess, "Popen", lambda cmd, cwd=None, env=None: FakeProc(calls, cmd, cwd, env)
    )
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/bin/{name}")
    return calls


# ------------------------------------------------------------------ routing


def test_bare_jk_lists(writer, jk):
    code, out, _ = jk()
    assert code == 0 and out.splitlines()[0] == "writer\tclaude-sonnet-5-5"


def test_agent_alone_filters_the_list(writer, jk):
    code, out, _ = jk("-H", "pi")
    assert code == 0 and out == "writer\topenrouter/deepseek/deepseek-v4.1-flash\n"


def test_session_options_in_any_order(writer, jk):
    for args in (
        ["-H", "claude", "-p", "writer"],
        ["-p", "writer", "-H", "claude"],
        ["--dry-run", "--harness", "claude", "--profile", "writer"],
    ):
        code, out, _ = jk(*args, "--dry-run")
        assert code == 0 and out.startswith("claude --add-dir"), args


def test_session_option_without_profile(writer, jk):
    code, _, err = jk("-m", "opus")
    assert code == 2 and "Missing option '--profile'" in err


def test_bare_profile_name_suggests_p(writer, jk):
    code, _, err = jk("writer")
    assert code == 2 and "To start that profile: jk -p writer" in err


def test_unknown_command(root, jk):
    code, _, err = jk("nope")
    assert code == 2 and "No such command 'nope'" in err and "jk -p" not in err


def test_help(root, jk):
    code, out, _ = jk("-h")
    assert code == 0 and "Start a session" in out and "--config" in out


@pytest.fixture(autouse=True)
def a_terminal(monkeypatch):
    """Tests run in whatever pane started them; a session test starts one only with a TTY."""
    monkeypatch.setattr(cli, "_interactive", lambda: True)


# ------------------------------------------------------------------ sessions


def test_dry_run_pi(writer, jk):
    s, pi, _ = writer
    code, out, _ = jk(
        "-p", "writer", "--dry-run"
    )  # selected by default_harness and default_provider.pi
    expected = [
        "pi", "--no-skills", "--skill", str(s), "--no-context-files", "--no-mcp",
        "--append-system-prompt", str(pi / "AGENTS.md"),
        "--model", "openrouter/deepseek/deepseek-v4.1-flash",
    ]  # fmt: skip
    assert code == 0 and out == shlex.join(expected) + "\n"


def test_dry_run_renders_shared_template(root, jk):
    base = root / "profiles/shared/code"
    base.mkdir(parents=True)
    (base / "profile.yaml").write_text("variables: {tone: friendly}\n")
    (base / "AGENTS.md.j2").write_text("Be {{ tone }}.")
    make_profile(
        root, "code", "extends: ../../../shared/code/profile.yaml\nvariables: {tone: exact}\n"
    )
    code, out, err = jk("-p", "code", "--dry-run")
    assert code == 0, err
    argv = shlex.split(out)
    prompt = Path(argv[argv.index("--append-system-prompt") + 1])
    assert prompt.read_text() == "Be exact."
    assert prompt.is_relative_to(config.cache_dir())


def test_provider_is_explicit_and_never_falls_back(root, jk):
    make_profile(root, "w")
    code, _, err = jk("--provider", "openai", "-p", "w", "--dry-run")
    assert code == 1 and "no pi/openai profile 'w'" in err
    openai = root / "profiles/pi/openai/w"
    openai.mkdir(parents=True)
    (openai / "profile.yaml").write_text("model: openai/gpt-6.1-terra\n")
    write_config(root, "default_provider:\n  pi: openai\n")
    code, out, err = jk("-p", "w", "--dry-run")
    assert code == 0 and "--model openai/gpt-6.1-terra" in out and "pi/openai/w" in err
    assert jk("--provider", "openrouter", "-p", "w", "--dry-run")[0] == 0


def test_old_layout_and_removed_A_do_not_launch(root, jk):
    old = root / "profiles/pi/old"
    old.mkdir(parents=True)
    (old / "profile.yaml").write_text("model: openrouter/deepseek/deepseek-v4.1-flash\n")
    code, _, err = jk("-p", "old", "--dry-run")
    assert code == 1 and "no pi/openrouter profile 'old'" in err
    assert jk("-A", "pi", "-p", "old", "--dry-run")[0] == 2


def test_model_overrides_cannot_bypass_provider(root, jk):
    make_profile(root, "w")
    for args in (
        ("-m", "openai/gpt-6-sol"),
        ("--set", "model=openai/gpt-6-sol"),
        ("--", "--model", "openai/gpt-6-sol"),
        ("--", "--api-key", "secret"),
    ):
        code, _, err = jk("-p", "w", "--dry-run", *args)
        assert code == 1 and ("not allowed" in err or "bypass" in err), args
    write_config(root, "allowed_models:\n  pi:\n    openrouter: [openrouter/another]\n")
    (root / "profiles/pi/openrouter/w/profile.yaml").write_text("model: openrouter/another\n")
    assert jk("-p", "w", "--dry-run")[0] == 0


def test_claude_provider_allowlist_blocks_model_changes(root, jk):
    make_profile(root, "w", agent="claude")
    for args in (
        ("-m", "openai/gpt-6-sol"),
        ("--set", "model=openai/gpt-6-sol"),
        ("--", "--model=other"),
    ):
        code, _, err = jk("-H", "claude", "-p", "w", "--dry-run", *args)
        assert code == 1 and ("not allowed" in err or "bypass" in err)
    assert jk("-H", "claude", "-p", "w", "-m", "claude-haiku-5-5", "--dry-run")[0] == 0


def test_dry_run_with_cwd(root, jk):
    (root / "my work").mkdir()
    make_profile(root, "w", f'cwd: "{root / "my work"}"')
    _, out, _ = jk("-p", "w", "--dry-run")
    assert out.startswith(f"cd {shlex.quote(str(root / 'my work'))} && pi ")


def test_extra_args_come_last(writer, jk):
    _, out, _ = jk("-H", "pi", "-p", "writer", "--dry-run", "--", "-p", "summarise", "--", "x")
    assert shlex.split(out)[-4:] == ["-p", "summarise", "--", "x"]


def test_overrides_for_one_run(writer, root, jk):
    (root / "cwd/sub").mkdir()
    make_skill(root / "skills-b/other")
    _, out, _ = jk(
        "-H", "claude", "-p", "writer", "-m", "claude-haiku-5-5", "-C", "sub", "--set", "tools=Read,Grep",
        "--set", "effort=high", "--set", "skills=other", "--dry-run",
    )  # fmt: skip
    words = shlex.split(out)
    assert words[1] == str(root / "cwd/sub")
    assert words[words.index("--tools") + 1] == "Read,Grep,Skill"
    assert words[words.index("--model") + 1] == "claude-haiku-5-5" and words[-1] == "high"
    session = Path(words[words.index("--add-dir") + 1])
    assert session.name == f".run-{os.getpid()}"  # one-run skills: not the shared folder
    links = session / ".claude/skills"
    assert [p.name for p in links.iterdir()] == ["other"]
    assert read_yaml(root / "profiles/claude/anthropic/writer/profile.yaml")["tools"] == ["Bash"]


@pytest.mark.parametrize(
    "args, err",
    [
        (["-H", "pi", "-p", "writer", "--set", "mcp=x"], "a pi profile has no mcp"),
        (["-H", "pi", "-p", "writer", "--set", "tools"], "use KEY=VALUE"),
        (["-p", "ghost"], "no pi/openrouter profile 'ghost'"),
        (["-H", "codex", "-p", "writer"], "no harness codex; available: claude, pi"),
        (["-p", "pi/writer"], "invalid profile name"),
    ],
)
def test_session_errors(writer, jk, started, args, err):
    code, out, stderr = jk(*args, "--dry-run")
    assert code == 1 and err in stderr and out == "" and started == []


def test_broken_profile_fails_dry_run_and_launch_alike(root, jk, started):
    make_profile(root, "w", "skills: [ghost]")
    _, _, dry = jk("-p", "w", "--dry-run")
    _, _, launch = jk("-p", "w")
    assert dry == launch and "ghost" in dry and started == []


def test_config_override_on_the_command_line(writer, jk):
    _, out, _ = jk("--config", "default_harness=claude", "-p", "writer", "--dry-run")
    assert out.startswith("claude ")
    code, _, err = jk("--config", "nope=1")
    assert code == 1 and "unknown key" in err


def test_launch_runs_the_agent_as_a_child(writer, jk, started, monkeypatch):
    monkeypatch.setenv("JK_NO_REGISTER", "1")  # no naming thread against the real Herdr
    code, _, _ = jk("--config", "measure.timeout=9", "-H", "pi", "-p", "writer", "--", "-x")
    [(cmd, cwd, env)] = started
    assert code == 0 and cmd[0] == "pi" and cmd[-1] == "-x" and cwd is None
    assert env["JK_SESSION"].endswith(f"/jk/sessions/{os.getpid()}")
    assert env["JK_PROFILE"] == "writer"
    assert (env["JK_HARNESS"], env["JK_PROVIDER"]) == ("pi", "openrouter")
    assert json.loads(env[config.OVERRIDES_ENV]) == {"measure.timeout": 9}  # for jk switch


def test_launch_cds_into_the_cwd(writer, jk, started, tmp_path):
    jk("-H", "pi", "-p", "writer", "-C", str(tmp_path))
    [(_, cwd, env)] = started
    assert cwd == tmp_path and env["PWD"] == str(tmp_path)


def test_agent_missing(writer, jk, started, monkeypatch):
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)
    code, _, err = jk("-H", "pi", "-p", "writer")
    assert code == 1 and "pi not found on PATH" in err and started == []
    assert jk("-H", "pi", "-p", "writer", "--dry-run")[0] == 0


def test_nested_session_is_refused(writer, jk, monkeypatch):
    monkeypatch.setenv("JK_SESSION", "/tmp/x")
    code, _, err = jk("-H", "pi", "-p", "writer")
    assert code == 1 and "already inside a jk session" in err


def test_launch_without_a_terminal_points_at_jk_send(writer, jk, started, monkeypatch):
    monkeypatch.setenv("HERDR_ENV", "1")  # an agent's Bash tool: Herdr, no TTY
    monkeypatch.setattr(cli, "_interactive", lambda: False)
    code, _, err = jk("-H", "pi", "-p", "writer", "--", "-p", "x")
    assert code == 1 and "jk send -p writer" in err and started == []


def test_launch_in_a_herdr_pane_with_a_tty_still_runs(writer, jk, started, monkeypatch):
    monkeypatch.setenv("HERDR_ENV", "1")
    code, _, _ = jk("-H", "pi", "-p", "writer", "--", "-x")
    assert code == 0 and started and started[0][0][-1] == "-x"


# switch: real child processes stand in for agents

SWITCH = (
    "import sys; from jk.cli import main; "
    "sys.exit(main(['switch', '-H', 'claude', '--provider', 'anthropic', '-p', 'b', '--set', 'effort=low']))"
)


@pytest.fixture
def fake_agents(root, monkeypatch):
    make_profile(root, "a")
    make_profile(root, "b", agent="claude")
    seen = []

    def build(name, agent=None, provider=None, extra=(), model=None, cwd=None, sets=None):
        seen.append((name, agent, provider, sets))
        code = {"a": SWITCH, "b": "import sys; sys.exit(3)"}[name]
        return Profile(name, root), [PYTHON, "-c", code]

    monkeypatch.setattr(cli, "build", build)
    return seen


def test_switch_replaces_the_agent(fake_agents, jk):
    code, _, _ = jk("-p", "a")
    assert code == 3 and fake_agents == [
        ("a", None, None, None),
        ("b", "claude", "anthropic", ["effort=low"]),
    ]


def test_switch_outside_a_session(root, jk):
    code, _, err = jk("switch", "-p", "x")
    assert code == 1 and "not inside a jk session" in err


def test_switch_to_a_bad_profile_leaves_the_agent(root, jk, monkeypatch):
    session = root / "session"
    session.mkdir()
    (session / "agent.pid").write_text("999999")
    monkeypatch.setenv("JK_SESSION", str(session))
    code, _, err = jk("switch", "-p", "ghost")
    assert (
        code == 1 and "no pi/openrouter profile 'ghost'" in err and not (session / "next").exists()
    )


# ------------------------------------------------------------------ listing


def test_ls_columns(root, jk):
    make_profile(
        root,
        "w",
        'description: "D"\nskills: [a, b]\ncontext: {tokens: 2240}\n',
    )
    make_profile(root, "plain", agent="claude")
    _, out, _ = jk("ls")
    assert out == "plain\tclaude-sonnet-5-5\nw\topenrouter/deepseek/deepseek-v4.1-flash\n"
    assert jk("list")[1] == out
    assert jk()[1] == out
    assert jk("ls", "-H", "claude")[1] == "plain\tclaude-sonnet-5-5\n"
    assert jk("ls", "--provider", "openrouter")[1] == "w\topenrouter/deepseek/deepseek-v4.1-flash\n"
    assert jk("ls", "--verbose")[1] == (
        "claude\tanthropic\tplain\t0\t\tclaude-sonnet-5-5\t\t\t\n"
        "pi\topenrouter\tw\t2\t2240\topenrouter/deepseek/deepseek-v4.1-flash\t\t\tD\n"
    )


def test_ls_shows_which_profiles_are_pinned(root, jk, tmp_path):
    make_profile(root, "free", "skills: [a, b]", agent="claude")
    make_profile(root, "notes", f"skills: []\ncwd: {tmp_path}", agent="claude")
    rows = {line.split("\t")[2]: line.split("\t")[9:] for line in jk("ls", "-vvv")[1].splitlines()}
    assert rows == {"free": ["-", "a,b"], "notes": [f"pinned:{tmp_path}", ""]}


COST = "cost: {input: 2.0, output: 10.0, cache_read: 0.2, cache_write: 2.5, turns_100: 0.4321}"


def test_ls_shows_the_stored_cost(root, jk):
    make_profile(root, "w", f"model: claude-sonnet-5-5\n{COST}", agent="claude")
    make_profile(root, "x", "model: claude-haiku-5-5", agent="claude")  # never measured
    fields = {
        line.split("\t")[2]: line.split("\t")[5:8] for line in jk("ls", "--verbose")[1].splitlines()
    }
    assert fields["w"] == ["claude-sonnet-5-5", "$2.00/$10.00", "$0.43"]
    assert fields["x"] == ["claude-haiku-5-5", "", ""]


def test_a_bad_cost_is_a_profile_error(root, jk):
    make_profile(root, "w", "cost: {input: 1}", agent="claude")
    assert "'cost' must be a mapping written by jk measure" in jk("ls", "--verbose")[1]


def test_ls_empty(root, jk):
    code, out, err = jk("ls", "-H", "claude")
    assert code == 0 and out == "" and "no claude profiles" in err


def test_ls_table_in_a_terminal(root, jk, monkeypatch):
    make_profile(root, "w", "context: {tokens: 2240}")
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True, raising=False)
    _, out, _ = jk()
    assert "NAME" in out and "MODEL" in out and "HARNESS" not in out
    assert "2.2k" in jk("ls", "--verbose")[1]


def test_version_names_the_checkout_commit(root, jk, monkeypatch, tmp_path):
    code, out, _ = jk("version")
    head = ["git", "-C", str(config.CHECKOUT), "log", "-1", "--format=commit %h %cs"]
    assert code == 0 and out.startswith("jk ")
    assert out.splitlines()[1] == subprocess.check_output(head, text=True).strip()
    defaults = config.defaults_file()  # found through CHECKOUT too, so keep the real one
    monkeypatch.setattr(config, "defaults_file", lambda: defaults)
    monkeypatch.setattr(config, "CHECKOUT", tmp_path)
    assert "not running from a git checkout" in jk("version")[1]


def test_ls_json_and_columns(root, jk):
    make_profile(root, "w", f"skills: [a, b]\n{COST}", agent="claude")
    [record] = json.loads(jk("ls", "--json")[1])
    assert record["name"] == "w" and record["skill_names"] == ["a", "b"]
    assert record["price"] == {"input": 2.0, "output": 10.0} and record["context"] is None
    assert json.loads(jk("ls", "--json", "--columns", "name,skills")[1]) == [
        {"name": "w", "skills": 2, "error": None}
    ]
    assert jk("ls", "-vvv", "--columns", "name, skill_names")[1] == "w\ta,b\n"
    assert jk("-H", "pi", "--json")[1] == "[]\n"
    code, _, err = jk("ls", "--columns", "nope")
    assert code == 1 and "--columns takes: harness" in err


def test_ls_vim(root, jk, monkeypatch):
    make_profile(root, "w", "model: claude-sonnet-5-5", agent="claude")
    code, _, err = jk("ls", "--vim")
    assert code == 1 and "needs a terminal" in err
    calls = []
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, **kw: calls.append(kw["input"]))
    assert jk("ls", "--vim")[0] == 0
    assert calls == ["NAME  MODEL\nw     claude-sonnet-5-5\n"]


def test_skills_command(root, jk):
    a = make_skill(root / "skills-a/tdd")
    make_skill(root / "skills-b/review")
    p = make_skill(root / "cwd/.claude/skills/tdd-lite")
    assert jk("skills", "tdd")[1] == f"tdd\tuser\t{a}\ntdd-lite\tproject\t{p}\n"


# ------------------------------------------------------------------ completion


def test_complete_commands_and_session_options(root, complete):
    commands = {
        "ls",
        "list",
        "new",
        "rm",
        "measure",
        "skills",
        "switch",
        "send",
        "reply",
        "close",
        "install",
        "doctor",
    }
    assert commands <= set(complete("jk "))
    assert {"-p", "--profile", "-H", "-m", "-C", "--dry-run", "--set"} <= set(complete("jk -"))


def test_complete_profiles(writer, root, complete):
    make_profile(root, "solo", agent="claude")
    assert complete("jk -p ") == ["writer"]  # only the selected harness/provider
    assert complete("jk -H pi -p ") == ["writer"]
    assert complete("jk rm -H claude ") == ["solo", "writer"]
    assert complete("jk send -p ") == ["writer"]
    assert complete("jk send -H pi -p ") == ["writer"]
    assert complete("jk send -H ") == ["claude", "pi"]
    assert complete("jk close -p ") == ["writer"]


def test_complete_values(root, complete):
    make_skill(root / "skills-a/tdd")
    assert complete("jk -H ") == ["claude", "pi"]
    assert complete("jk skills t") == ["tdd"]
    assert complete("jk install completion ") == ["zsh", "bash", "fish"]
    assert "default_harness=" in complete("jk --config ")
    assert set(complete("jk -H pi --provider ")) == {"openrouter", "openai"}
    assert complete("jk --config profiles.") == ["profiles.root=", "profiles.bundled="]


def test_complete_set_keys_follow_the_agent(writer, complete):
    assert complete("jk -H pi -p writer --set ") == ["model=", "effort=", "tools=", "skills="]
    assert "mcp=" in complete("jk -H claude -p writer --set ")
    assert "skills=" not in complete("jk new x -H pi --set ")


def test_complete_run_options_after_a_profile(writer, complete):
    assert "--dry-run" in complete("jk -p writer --d")


# ------------------------------------------------------------------ new / rm


def test_new_with_flags(root, jk):
    make_skill(root / "skills-a/review")
    claude_json(root, {"mcpServers": {"c7": {}}, "claudeAiMcpEverConnected": ["claude.ai Gmail"]})
    code, _, err = jk(
        "new", "r", "-H", "claude", "-s", "review", "-d", "PR review", "--set", "mcp=c7",
        "--set", "connectors=Gmail", "-y",
    )  # fmt: skip
    folder = root / "profiles/claude/anthropic/r"
    assert code == 0 and "jk -H claude --provider anthropic -p r --dry-run" in err
    assert read_yaml(folder / "profile.yaml") == {
        "name": "r",
        "description": "PR review",
        "skills": ["review"],
        "model": "claude-sonnet-5-5",  # the first of config's models.claude
        "mcp": ["c7"],
        "connectors": ["Gmail"],
    }
    assert (folder / "AGENTS.md").read_text() == ""


def test_new_defaults_to_default_harness(root, jk):
    write_config(root, "default_harness: claude\n")
    assert (
        jk("new", "w", "-d", "x", "-y")[0] == 0
        and (root / "profiles/claude/anthropic/w/profile.yaml").is_file()
    )


def test_new_in_a_tracked_folder_is_linked(root, jk):
    assert jk("new", "x", "-d", "x", "--in", str(root / "repo"), "-y")[0] == 0
    assert (root / "profiles/pi/openrouter/x").readlink() == root / "repo/pi/openrouter/x"


@pytest.mark.parametrize(
    "args, err",
    [
        (["new", "w", "-s", "ghost", "-y"], "skill(s) not found: ghost"),
        (["new", ".hidden", "-y"], "cannot be a profile name"),
        (["new", "w", "--set", "mcp=x", "-y"], "a pi profile has no mcp"),
        (["new", "w", "-H", "claude", "--set", "mcp=ghost", "-y"], "MCP server(s) not found"),
        (["new", "w", "-H", "claude", "--set", "connectors=Slack", "-y"], "connector(s) not found"),
        (["new", "w", "-H", "codex", "-y"], "no adapter for codex"),
        (["new"], "pass a profile name"),
        (["new", "w", "-y"], "pass a description with -d"),
        (["new", "w", "-d", " ", "-y"], "pass a description with -d"),
    ],
)
def test_new_writes_nothing_on_error(root, jk, args, err):
    code, _, stderr = jk(*args)
    assert code == 1 and err in stderr and list((root / "profiles").rglob("*")) == []


def test_name_must_match_the_folder(root, jk):
    make_profile(root, "writer", "name: other")
    code, _, err = jk("-H", "pi", "-p", "writer", "--dry-run")
    assert code == 1 and "name 'other' is not the folder's name 'writer'" in err


def test_new_existing(root, jk):
    make_profile(root, "w")
    assert "already exists" in jk("new", "w", "-y")[2]


def test_new_asks_for_what_the_flags_leave_out(root, jk, answers):
    make_skill(root / "skills-a/tdd")
    make_skill(root / "skills-b/tdd")
    claude_json(root, {"mcpServers": {"c7": {}}, "claudeAiMcpEverConnected": ["claude.ai Gmail"]})
    write_config(root, f"profiles:\n  bundled: {root / 'bundle'}\n")
    (root / "bundle").mkdir()
    asked = answers(
        {
            "Harness": "claude",
            "Profile name": "wiz",
            "Description": "By questions",
            "Working directory": "",
            "Skills": ["tdd"],
            "Model": "claude-haiku-5-5",
            "Claude Code MCP servers": ["c7"],
            "claude.ai connectors": [],
            "Where should it live": "bundled",
        }
    )
    assert jk("new")[0] == 0
    assert read_yaml(root / "bundle/claude/anthropic/wiz/profile.yaml") == {
        "name": "wiz",
        "description": "By questions",
        "skills": ["tdd"],
        "model": "claude-haiku-5-5",
        "mcp": ["c7"],
    }
    assert (
        root / "profiles/claude/anthropic/wiz"
    ).readlink() == root / "bundle/claude/anthropic/wiz"
    assert len(asked) == 9


def test_new_asks_only_what_is_missing(root, jk, answers):
    write_config(root, f"profiles:\n  bundled: {root / 'none'}\n")
    asked = answers({"Working directory": "", "Skills": [], "Model": "m"})
    assert (
        jk(
            "new",
            "w",
            "-H",
            "pi",
            "-d",
            "x",
            "--set",
            "model=openrouter/deepseek/deepseek-v4.1-flash",
        )[0]
        == 0
    )
    assert [q.split()[0] for q in asked] == ["Working", "Skills"]  # --set model= skips Model


def test_new_cancelled_writes_nothing(root, jk, answers):
    answers({"Harness": None})
    assert jk("new")[0] == 1 and list((root / "profiles").rglob("*")) == []


def test_skill_choices_mark_shadowed_names(root):
    make_skill(root / "skills-a/tdd")
    make_skill(root / "skills-b/tdd")
    (root / "skills-a/tdd/SKILL.md").write_text(
        "---\nname: tdd\ndescription: >\n  Red,\n  green.\n---\n"
    )
    header, *choices = cli._skill_choices(root / "cwd")
    assert isinstance(header, cli.questionary.Separator) and header.title.split() == [
        "NAME",
        "ORIGIN",
        "DESCRIPTION",
    ]
    assert [c.value for c in choices] == ["tdd", "user:tdd"]
    assert choices[0].title.split() == ["tdd", "user", "Red,", "green."]  # aligned columns


def test_rm_link_keeps_the_target(root, jk):
    target = root / "repo/pi/openrouter/w"
    target.mkdir(parents=True)
    (target / "profile.yaml").write_text("")
    (root / "profiles/pi/openrouter").mkdir(parents=True)
    (root / "profiles/pi/openrouter/w").symlink_to(target)
    assert (
        jk("rm", "w")[0] == 0
        and not (root / "profiles/pi/openrouter/w").is_symlink()
        and target.is_dir()
    )


def test_rm_deletes_the_linked_folder_only_when_asked_to(root, jk, answers):
    for name in ("a", "b"):
        (root / f"repo/pi/openrouter/{name}").mkdir(parents=True)
        (root / f"repo/pi/openrouter/{name}/profile.yaml").write_text("")
        (root / "profiles/pi/openrouter").mkdir(parents=True, exist_ok=True)
        (root / f"profiles/pi/openrouter/{name}").symlink_to(root / f"repo/pi/openrouter/{name}")
    answers({"Also delete": False})
    assert jk("rm", "a")[0] == 0 and (root / "repo/pi/openrouter/a").is_dir()
    asked = answers({"Also delete": True})
    code, out, _ = jk("rm", "b", "--yes")
    assert code == 0 and not (root / "repo/pi/openrouter/b").exists() and "and deleted" in out
    assert asked[-1].startswith("Also delete the folders these links point to?")


def test_rm_never_deletes_a_linked_folder_without_a_terminal(root, jk):
    (root / "repo/pi/openrouter/a").mkdir(parents=True)
    (root / "repo/pi/openrouter/a/profile.yaml").write_text("")
    (root / "profiles/pi/openrouter").mkdir(parents=True)
    (root / "profiles/pi/openrouter/a").symlink_to(root / "repo/pi/openrouter/a")
    assert jk("rm", "a", "--yes")[0] == 0 and (root / "repo/pi/openrouter/a").is_dir()


def test_rm_real_folder_asks(root, jk, answers):
    make_profile(root, "w")
    answers({"Delete": False})
    assert jk("rm", "w")[0] == 1 and (root / "profiles/pi/openrouter/w").is_dir()
    answers({"Delete": True})
    assert jk("rm", "-H", "pi", "w")[0] == 0 and not (root / "profiles/pi/openrouter/w").exists()


def test_rm_several_confirms_once(root, jk, answers):
    make_profile(root, "a")
    make_profile(root, "b")
    asked = answers({"Delete": True})
    assert jk("rm", "a", "b")[0] == 0 and not (root / "profiles/pi/openrouter/a").exists()
    assert not (root / "profiles/pi/openrouter/b").exists() and len(asked) == 1


def test_rm_without_names_picks_from_a_table(root, jk, answers):
    make_profile(root, "a", "description: first")
    keep = make_profile(root, "b")
    asked = answers({"Remove which": [root / "profiles/pi/openrouter/a"], "Delete": True})
    assert jk("rm")[0] == 0 and not (root / "profiles/pi/openrouter/a").exists() and keep.is_dir()
    assert asked == [
        "Remove which profiles?",
        f"Delete these and everything in them?\n  {root / 'profiles/pi/openrouter/a'}",
    ]


def test_a_broken_link_is_listed_first_and_named_by_jk_new(root, jk, answers, monkeypatch):
    make_profile(root, "a")
    (root / "profiles/pi/openrouter/zz").symlink_to(root / "gone")
    code, _, err = jk("new", "zz", "-d", "x", "-y")
    assert code == 1 and "broken link" in err and "jk rm -H pi --provider openrouter zz" in err
    answers({})
    rows = []

    def pick(message, choices, **kwargs):
        rows.extend(c.title.split()[:4] for c in choices[1:])
        return Answer([choices[1].value])

    monkeypatch.setattr(cli.questionary, "checkbox", pick)
    assert jk("rm")[0] == 0 and not (root / "profiles/pi/openrouter/zz").is_symlink()
    assert rows[0] == ["pi", "zz", "broken", "link"]  # listed first
    assert jk("new", "zz", "-d", "x", "-y")[0] == 0


def test_rm_without_names_needs_a_terminal(root, jk):
    make_profile(root, "a")
    assert "pass the profiles to remove" in jk("rm")[2]


def test_rm_real_folder_needs_yes_without_a_terminal(root, jk):
    make_profile(root, "w")
    assert "--yes" in jk("rm", "w")[2]
    assert jk("rm", "w", "--yes")[0] == 0 and not (root / "profiles/pi/openrouter/w").exists()


# ------------------------------------------------------------------ measure

PI_OUT = json.dumps({"type": "message_end", "message": {"usage": {"input": 2200, "cacheRead": 40}}})
CLAUDE_OUT = json.dumps({"result": "**Tokens:** 36.5k / 1m (4%)"})


@pytest.fixture
def probes(monkeypatch):
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        out = CLAUDE_OUT if cmd[0] == "claude" else PI_OUT
        return subprocess.CompletedProcess(cmd, 0, out, "")

    monkeypatch.setattr(measure.subprocess, "run", run)
    return calls


def test_measure_writes_context_and_keeps_comments(root, jk, probes):
    folder = make_profile(root, "w", "# mine\ndescription: d  # why\n", agent="claude")
    code, out, _ = jk("measure", "-H", "claude", "w")
    assert code == 0 and out == "claude/anthropic\tw\t36.5k\tunpriced\n"
    assert (folder / "profile.yaml").read_text().startswith("# mine\ndescription: d  # why\n")
    ctx = read_yaml(folder / "profile.yaml")["context"]
    assert ctx == {"tokens": 36500}
    assert "tokens: 36500  # measured 20" in (folder / "profile.yaml").read_text()
    assert probes[0][-4:] == ["-p", "/context", "--output-format", "json"]


def test_measure_stores_the_cost_and_drops_it_when_unpriced(root, jk, probes):
    (root / "cache/jk").mkdir(parents=True)
    rate = {"prompt": "0.000002", "completion": "0.00001", "input_cache_read": "0.0000002"}
    (root / "cache/jk/prices.json").write_text(json.dumps({"anthropic/claude-sonnet-5.5": rate}))
    folder = make_profile(root, "w", "model: claude-sonnet-5-5", agent="claude")
    code, out, _ = jk("measure", "-H", "claude", "w")
    cost = read_yaml(folder / "profile.yaml")["cost"]
    assert "turns_100:" in (text := (folder / "profile.yaml").read_text()) and "priced 20" in text
    assert code == 0 and out.endswith(f"\t${cost['turns_100']:.2f}/100 turns\n")
    assert "model" not in cost and cost["input"] == 2.0
    assert cost["cache_read"] == 0.2 and cost["cache_write"] == 2.0  # no write rate: input
    (folder / "profile.yaml").write_text("model: claude-haiku-5-5\n" + COST)
    jk("measure", "-H", "claude", "w")
    assert "cost" not in read_yaml(folder / "profile.yaml")


def test_measure_all_of_every_agent(writer, jk, probes):
    assert jk("measure", "--all-agents")[0] == 0
    by_agent = {c[0]: c for c in probes}
    assert sorted(by_agent) == ["claude", "pi"]
    assert by_agent["pi"][-3:] == ["--no-session", "-p", "Reply with only: ok"]


def test_measure_asks_which_agents(writer, jk, probes, answers):
    answers({"Measure which agents": "pi"})
    assert jk("measure")[0] == 0 and [c[0] for c in probes] == ["pi"]


def test_measure_without_a_terminal_needs_a_flag(writer, jk, probes):
    assert "--all-agents" in jk("measure")[2] and probes == []


def test_failed_measure_writes_nothing(root, jk, monkeypatch):
    folder = make_profile(root, "w")
    before = (folder / "profile.yaml").read_text()
    monkeypatch.setattr(
        measure.subprocess, "run", lambda cmd, **k: subprocess.CompletedProcess(cmd, 1, "", "boom")
    )
    code, _, err = jk("measure", "w")
    assert code == 1 and "pi exited with 1: boom" in err
    assert (folder / "profile.yaml").read_text() == before


# ------------------------------------------------------------------ install / uninstall / doctor


@pytest.fixture
def checkout(root):
    """Bundled profiles and the jumpkit skill, wired through jk's config."""
    bundle = root / "bundle"
    for agent, name in (("pi", "a"), ("claude", "a"), ("pi", "b")):
        provider = "openrouter" if agent == "pi" else "anthropic"
        (bundle / agent / provider / name).mkdir(parents=True)
        (bundle / agent / provider / name / "profile.yaml").write_text(
            f"model: {('openrouter/deepseek/deepseek-v4.1-flash' if agent == 'pi' else 'claude-sonnet-5-5')}\n"
        )
    write_config(root, f"profiles:\n  bundled: {bundle}\nskill:\n  source: {GIT}\n")
    return bundle, GIT


GIT = "git@host:me/jumpkit.git"


@pytest.fixture
def npx(root, monkeypatch):
    """A fake `npx skills`: records each command, copies on add, deletes on remove."""
    calls, dest = [], root / "home/.claude/skills/jumpkit"

    def run(cmd, **_):
        calls.append(cmd)
        if cmd[3] == "add":
            make_skill(dest)
        elif cmd[3] == "remove":
            shutil.rmtree(dest, ignore_errors=True)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(cli.subprocess, "run", run)
    return calls


def test_install_everything_then_doctor_then_uninstall(root, jk, checkout, npx, monkeypatch):
    bundle, _ = checkout
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/bin/{name}")
    home = root / "home"
    assert jk("install")[0] == 0
    assert (root / "profiles/pi/openrouter/a").readlink() == bundle / "pi/openrouter/a"
    assert (root / "profiles/claude/anthropic/a").readlink() == bundle / "claude/anthropic/a"
    agents = ["-a", "claude-code", "pi"]
    assert npx == [
        ["npx", "--yes", "skills", "add", GIT, "--copy", *agents, "-g", "-s", "jumpkit", "-y"]
    ]
    assert (home / ".zfunc/_jk").read_text().startswith("#compdef jk")
    code, out, _ = jk("doctor")
    assert code == 0 and "✗" not in out and "profile claude/anthropic a linked" in out
    assert jk("uninstall")[0] == 0
    assert (
        list((root / "profiles/pi/openrouter").iterdir()) == []
        and not (home / ".zfunc/_jk").exists()
    )
    assert npx[1] == ["npx", "--yes", "skills", "remove", "-g", "-s", "jumpkit", "-y"]
    code, out, _ = jk("doctor")
    assert code == 1 and "fix: jk install skill" in out and "fix: jk install profiles" in out


def test_install_profiles_keeps_what_is_not_its_own(root, jk, checkout):
    bundle, _ = checkout
    make_profile(root, "b")  # a real folder where the bundle has pi/b
    other = root / "other/a"
    other.mkdir(parents=True)
    (root / "profiles/claude/anthropic").mkdir(parents=True)
    (root / "profiles/claude/anthropic/a").symlink_to(other)
    assert jk("install", "profiles")[0] == 0
    _, out, err = jk("install", "profiles")
    assert "ok      pi/openrouter a" in out and "a real folder" in err and "a link to" in err
    assert (root / "profiles/claude/anthropic/a").readlink() == other
    jk("install", "profiles", "--force")
    assert (root / "profiles/claude/anthropic/a").readlink() == bundle / "claude/anthropic/a"
    assert not (root / "profiles/pi/openrouter/b").is_symlink()


def test_install_profiles_from_another_folder(root, jk):
    src = root / "elsewhere"
    (src / "pi/openrouter/z").mkdir(parents=True)
    (src / "pi/openrouter/z/profile.yaml").write_text(
        "model: openrouter/deepseek/deepseek-v4.1-flash\n"
    )
    assert jk("install", "profiles", "--from", str(src))[0] == 0
    assert (root / "profiles/pi/openrouter/z").readlink() == src / "pi/openrouter/z"
    assert jk("uninstall", "profiles", "--from", str(src))[0] == 0
    assert not (root / "profiles/pi/openrouter/z").exists()


def test_install_without_a_checkout(root, jk):
    write_config(root, f"profiles:\n  bundled: {root / 'missing'}\n")
    assert "pass --from DIR" in jk("install", "profiles")[2]


def test_bare_install_skips_profiles_without_a_bundle(root, jk, npx):
    write_config(root, f"profiles:\n  bundled: {root / 'missing'}\nskill:\n  source: {GIT}\n")
    assert jk("install")[0] == 0 and jk("uninstall")[0] == 0


def test_install_skill_replaces_the_old_link(root, jk, checkout, npx):
    dest = root / "home/.claude/skills/jumpkit"
    dest.parent.mkdir(parents=True)
    dest.symlink_to(make_skill(root / "checkout/jumpkit"))
    assert "✗ skill" in jk("doctor")[1]  # a link is the old install, not the copy
    assert f"unlink  {dest}" in jk("install", "skill")[1]
    assert not dest.is_symlink() and f"✓ skill {dest}" in jk("doctor")[1]


def test_install_skill_from_the_checkouts_remote(root, jk, monkeypatch):
    calls = []

    def run(cmd, **_):
        calls.append(cmd)
        out = f"{GIT}\n" if cmd[0] == "git" else ""
        return subprocess.CompletedProcess(cmd, 0 if cmd[0] == "git" else 1, out)

    monkeypatch.setattr(cli.subprocess, "run", run)
    code, _, err = jk("install", "skill")
    assert code == 1 and calls[1][4] == GIT and "failed: npx --yes skills add" in err
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, **_: subprocess.CompletedProcess(cmd, 2))
    assert "set skill.source" in jk("install", "skill")[2]


def test_completion_print_and_foreign_script(root, jk, checkout):
    code, out, _ = jk("install", "completion", "zsh", "--print")
    assert code == 0 and out.startswith("#compdef jk") and out.endswith("\n")
    script = root / "home/.zfunc/_jk"
    script.parent.mkdir(parents=True)
    script.write_text("mine")
    assert "not jk's script" in jk("uninstall", "completion")[2] and script.read_text() == "mine"
    assert "unsupported shell" in jk("install", "completion", "tcsh")[2]


def test_doctor_reports_broken_and_stray_profiles(root, jk, checkout):
    (root / "profiles/pi/openrouter").mkdir(parents=True)
    (root / "profiles/pi/openrouter/gone").symlink_to(root / "nowhere")
    (root / "profiles/stray").mkdir()
    (root / "profiles/stray/profile.yaml").write_text("")
    code, out, _ = jk("doctor")
    assert (
        code == 1
        and "profile pi/openrouter gone: broken link" in out
        and "jk rm -H pi --provider openrouter gone" in out
    )
    assert "into an agent folder" in out


def test_plugin_skill_by_qualified_name(root, jk):
    install_plugin(root, "p@m", "plugged")
    make_profile(root, "w", "skills: [p:plugged]", agent="claude")
    assert jk("-H", "claude", "-p", "w", "--dry-run")[0] == 0


# ----------------------------------------------------------------------- close


def test_close_survives_a_profile_that_cannot_resolve_its_skills(root, jk, monkeypatch):
    make_profile(root, "good", agent="claude")
    make_profile(root, "bad", yaml="skills: [no-such-skill]\n", agent="claude")
    make_profile(root, "torn", yaml="::: not yaml [", agent="claude")
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")
    calls = []

    def call(*args):
        calls.append(args)
        if args[:2] == ("agent", "list"):
            return {"agents": []}
        return {}

    monkeypatch.setattr(cli.herdr, "call", call)
    code, _, err = jk("close")
    assert code == 0 and "no finished instances" in err
    assert "skipping torn" in err and "no-such-skill" not in err
    assert calls == [("agent", "list")]
