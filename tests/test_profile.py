from pathlib import Path

import pytest
from conftest import make_profile, make_skill, write_config

from jk.profile import (
    ProfileError,
    allowed_model,
    find,
    inherited_config,
    list_profiles,
    load,
    profiles_root,
    read_config,
)
from jk.skills import SkillError


def test_root_from_env(root):
    assert profiles_root() == root / "profiles"


def test_root_default(root, monkeypatch):
    monkeypatch.delenv("JK_PROFILES")
    assert profiles_root() == root / "home/.config/jk/profiles"


# find


def test_find_requires_selected_harness(root):
    make_profile(root, "w", agent="claude")
    with pytest.raises(ProfileError, match="no pi/openrouter profile"):
        find("w")
    assert find("w", "claude") == ("claude", "w")


def test_find_shared_name_uses_default_harness(root):
    make_profile(root, "w", agent="pi")
    make_profile(root, "w", agent="claude")
    assert find("w") == ("pi", "w")
    assert find("w", "claude") == ("claude", "w")
    write_config(root, "default_harness: claude\n")
    assert find("w") == ("claude", "w")


def test_find_does_not_fall_back(root):
    make_profile(root, "w", agent="claude")
    with pytest.raises(ProfileError, match="no pi/openrouter profile"):
        find("w")


@pytest.mark.parametrize(
    "name, agent, err",
    [
        ("ghost", None, "no pi/openrouter profile 'ghost'"),
        ("w", "claude", "no claude/anthropic profile 'w'"),
        ("w", "codex", "no harness codex"),
        ("pi/w", None, "invalid profile name"),
    ],
)
def test_find_errors(root, name, agent, err):
    make_profile(root, "w")
    with pytest.raises(ProfileError, match=err):
        find(name, agent)


def test_inherited_config_replaces_lists_and_overrides_variables(root):
    base = root / "profiles/shared/code"
    base.mkdir(parents=True)
    (base / "profile.yaml").write_text(
        "skills: [a]\nvariables: {audience: everyone, tone: formal}\n"
    )
    child = root / "profiles/pi/openrouter/code"
    child.mkdir(parents=True)
    (child / "profile.yaml").write_text(
        "extends: ../../../shared/code/profile.yaml\nskills: []\nvariables: {tone: concise}\n"
    )
    assert inherited_config(child, root / "profiles") == {
        "skills": [],
        "variables": {"audience": "everyone", "tone": "concise"},
    }


def test_inherited_relative_cwd_and_skill_paths(root):
    base = root / "profiles/shared/code"
    base.mkdir(parents=True)
    (base / "profile.yaml").write_text("cwd: .\nskills: [./local-skill]\n")
    make_profile(root, "code", "extends: ../../../shared/code/profile.yaml\n")
    (base / "local-skill/SKILL.md").parent.mkdir()
    (base / "local-skill/SKILL.md").write_text("---\nname: local-skill\n---\n")
    loaded = load("code")
    assert loaded.cwd == base
    assert loaded.skills == (base / "local-skill",)


def test_inherited_config_symlink_boundary(root):
    source = root / "source/profiles"
    child = source / "pi/openrouter/code"
    child.mkdir(parents=True)
    base = source / "shared/code"
    base.mkdir(parents=True)
    (base / "profile.yaml").write_text("skills: [a]\n")
    (child / "profile.yaml").write_text("extends: ../../../shared/code/profile.yaml\n")
    link = root / "profiles/pi/openrouter/code"
    link.parent.mkdir(parents=True)
    link.symlink_to(child)
    assert inherited_config(link, source) == {"skills": ["a"]}
    (child / "profile.yaml").write_text("extends: ../../../../../outside/profile.yaml\n")
    with pytest.raises(ProfileError, match="escapes"):
        inherited_config(link, source)


def test_render_inherited_template_and_undefined_variable(root):
    base = root / "profiles/shared/code"
    base.mkdir(parents=True)
    (base / "profile.yaml").write_text("variables: {tone: gentle}\n")
    (base / "AGENTS.md.j2").write_text("Be {{ tone }}.")
    make_profile(
        root, "code", "extends: ../../../shared/code/profile.yaml\nvariables: {tone: concise}\n"
    )
    assert load("code").prompt.read_text() == "Be concise."
    make_profile(
        root,
        "code",
        "extends: ../../../shared/code/profile.yaml\nvariables: {tone: thorough}\n",
        agent="claude",
    )
    assert load("code", agent="claude").prompt.read_text() == "Be thorough."
    (base / "AGENTS.md.j2").write_text("Be {{ missing }}.")
    with pytest.raises(ProfileError, match="missing"):
        load("code")
    (base / "AGENTS.md.j2").write_text("{{ tone.__class__ }}")
    with pytest.raises(ProfileError, match="unsafe|access"):
        load("code")


def test_inherited_config_cycle_and_missing(root):
    folder = root / "profiles/shared/a"
    folder.mkdir(parents=True)
    (folder / "profile.yaml").write_text("extends: profile.yaml\n")
    with pytest.raises(ProfileError, match="cycle"):
        inherited_config(folder, root / "profiles")
    (folder / "profile.yaml").write_text("extends: missing/profile.yaml\n")
    with pytest.raises(ProfileError, match="missing inherited profile"):
        inherited_config(folder, root / "profiles")


def test_tracked_openai_models_match_chosen_tiers(root):
    profiles = Path(__file__).resolve().parents[1] / "profiles"
    openai = {f.parent.name for f in (profiles / "pi/openai").glob("*/profile.yaml")}
    claude = {f.parent.name for f in (profiles / "claude/anthropic").glob("*/profile.yaml")}
    assert openai == claude
    for name in openai:
        model = read_config(profiles / "pi/openai" / name, "pi")["model"]
        claude_model = read_config(profiles / "claude/anthropic" / name, "claude")["model"]
        expected = (
            "openai/gpt-6-luna"
            if name in {"router", "games", "orchestrator", "notes-keeper"}
            else "openai/gpt-6.2-sol"
            if name in {"code", "wiki-writer", "blog-writer"}
            else "openai/gpt-6.1-terra"
            if "sonnet" in claude_model or name in {"notes-writer", "plan-writer"}
            else "openai/gpt-6-luna"
        )
        assert model == expected, name
        allowed_model("pi", "openai", model)
    allowed_model("pi", "openai", "openai/gpt-6.2-astra")


# profile.yaml

FULL_CLAUDE = """
description: d
cwd: .
skills: [s]
model: claude-sonnet-5-5
effort: medium
tools: [Bash, Read]
mcp: [context7]
connectors: [Gmail]
"""


def test_load_claude_profile(root):
    make_skill(root / "skills-a/s")
    folder = make_profile(root, "w", FULL_CLAUDE, prompt="Be terse.", agent="claude")
    p = load("w", agent="claude")
    assert (p.agent, p.name, p.path, p.description) == ("claude", "w", folder, "d")
    assert p.options == {
        "model": "claude-sonnet-5-5",
        "effort": "medium",
        "tools": ["Bash", "Read"],
        "mcp": ["context7"],
        "connectors": ["Gmail"],
    }
    assert p.skills == (root / "skills-a/s",) and p.prompt == folder / "AGENTS.md"
    assert p.cwd == folder


def test_minimal_profile(root):
    make_profile(root, "w")
    p = load("w")
    assert (p.agent, p.options, p.skills, p.prompt, p.cwd) == (
        "pi",
        {"model": "openrouter/deepseek/deepseek-v4.1-flash"},
        (),
        None,
        None,
    )


@pytest.mark.parametrize(
    "yaml, err",
    [
        ("skill: [x]", "unknown key\\(s\\) for a pi profile: skill"),
        ("mcp: [x]", "unknown key\\(s\\) for a pi profile: mcp"),  # another agent's key
        ("skills: x", "'skills' must be a list of strings"),
        ("model: 1", "'model' must be a string"),
        ("context: 3", "'context' must be a mapping"),
        ("context: {tokens: true}", "'context'"),
        ("context: {tokens: 5, measured: 2026-01-01T00:00:00Z}", "'context'"),
        ("skills: [", "profile.yaml"),
        ("- a", "must be a mapping"),
        ("cwd: /nope/nowhere", "cwd /nope/nowhere is not a directory"),
    ],
)
def test_bad_profile(root, yaml, err):
    make_profile(root, "w", yaml)
    with pytest.raises(ProfileError, match=err):
        load("w")


def test_yaml_12_keeps_no_a_string(root):
    make_skill(root / "skills-a/no")
    make_profile(root, "w", "skills: [no]")
    assert load("w").skills == (root / "skills-a/no",)


@pytest.mark.parametrize("prompt", [None, "", "  \n"])
def test_empty_prompt_is_none(root, prompt):
    make_profile(root, "w", prompt=prompt)
    assert load("w").prompt is None


def test_cwd_forms(root):
    (root / "home/work").mkdir()
    make_profile(root, "a", 'cwd: "~/work"')
    assert load("a").cwd == root / "home/work"


def test_run_overrides(root):
    make_skill(root / "skills-a/x")
    make_profile(root, "w", "model: claude-sonnet-5-5\nskills: []", agent="claude")
    (root / "cwd/sub").mkdir()
    p = load(
        "w",
        agent="claude",
        cwd="sub",
        model="claude-haiku-5-5",
        options={"effort": "high"},
        skills_=["x"],
    )
    assert p.cwd == root / "cwd/sub" and p.skills == (root / "skills-a/x",)
    assert p.options == {"model": "claude-haiku-5-5", "effort": "high"}


def test_missing_skills_listed_together(root):
    make_profile(root, "w", "skills: [ghost, ~/nope/x]")
    with pytest.raises(SkillError, match="ghost, ~/nope/x.*jk skills"):
        load("w")


def test_broken_link(root):
    (root / "profiles/pi").mkdir()
    (root / "profiles/pi/openrouter").mkdir()
    (root / "profiles/pi/openrouter/w").symlink_to(root / "nowhere")
    with pytest.raises(ProfileError, match="broken link"):
        load("w")


# listing


def test_list_profiles(root):
    make_profile(root, "b", 'description: "B"\nskills: [x, y]')
    make_profile(root, "a", agent="claude")
    elsewhere = root / "repo/pi/c"
    elsewhere.mkdir(parents=True)
    (elsewhere / "profile.yaml").write_text(
        "context: {tokens: 5}\nmodel: openrouter/deepseek/deepseek-v4.1-flash\n"
    )
    (root / "profiles/pi/openrouter/c").symlink_to(elsewhere)
    (root / "profiles/pi/openrouter/gone").symlink_to(root / "nowhere")
    make_profile(root, "bad", "nope: 1")
    (root / "profiles/pi/openrouter/plain-folder").mkdir()  # not a profile: skipped
    (root / "profiles/stray").mkdir()
    (root / "profiles/stray/profile.yaml").write_text("")
    rows = {(e.agent, e.provider, e.name): e for e in list_profiles()}
    assert list(rows) == [
        ("?", "", "stray"),
        ("claude", "anthropic", "a"),
        ("pi", "openrouter", "b"),
        ("pi", "openrouter", "bad"),
        ("pi", "openrouter", "c"),
        ("pi", "openrouter", "gone"),
    ]
    assert (
        rows["pi", "openrouter", "b"].skills == 2
        and rows["pi", "openrouter", "b"].description == "B"
    )
    assert (
        rows["pi", "openrouter", "c"].link == elsewhere
        and rows["pi", "openrouter", "c"].context["tokens"] == 5
    )
    assert "broken link" in rows["pi", "openrouter", "gone"].error
    assert "unknown key" in rows["pi", "openrouter", "bad"].error
    assert "not in an agent folder" in rows["?", "", "stray"].error


def test_list_without_root(root, monkeypatch):
    monkeypatch.setenv("JK_PROFILES", str(root / "missing"))
    assert list_profiles() == []


def test_single_defaults_to_false_and_reads_true(root):
    make_profile(root, "many", "skills: []")
    make_profile(root, "one", "skills: []\nsingle: true")
    assert load("many").single is False and load("one").single is True


def test_single_must_be_a_boolean(root):
    make_profile(root, "bad", "skills: []\nsingle: yes please")
    with pytest.raises(ProfileError, match="'single' must be true or false"):
        load("bad")
