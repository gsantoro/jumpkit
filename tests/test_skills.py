import json

import pytest
from conftest import install_plugin, make_skill, pi_settings

from jk.skills import SkillError, catalog, resolve, user_roots


def found(root):
    return [(s.name, s.origin, s.path) for s in catalog(root / "cwd")]


def test_user_roots_default_to_every_agents_own(root, monkeypatch):
    monkeypatch.delenv("JK_SKILL_ROOTS")
    home = root / "home"
    assert user_roots() == [
        home / ".claude/skills",
        home / ".agents/skills",
        home / ".pi/agent/skills",
    ]


def test_user_roots_from_env(root):
    assert user_roots() == [root / "skills-a", root / "skills-b"]


def test_project_folders(root):
    a = make_skill(root / "cwd/.claude/skills/review")
    b = make_skill(root / "cwd/.agents/skills/lint")
    c = make_skill(root / "cwd/.pi/skills/fmt")
    assert found(root) == [("review", "project", a), ("lint", "project", b), ("fmt", "project", c)]


def test_claude_plugin_skills(root):
    path = install_plugin(root, "tools@m", "example-skill")
    assert found(root) == [("example-skill", "tools", path / "skills/example-skill")]


def test_pi_package_sources(root):
    git = root / "home/.pi/agent/git/github.com/mattpocock/skills"
    tdd = make_skill(git / "skills/engineering/tdd")
    manifest = root / "pkg-manifest"
    jumpkit = make_skill(manifest / ".claude/skills/jumpkit")
    make_skill(manifest / "other/skip")  # not in the manifest
    (manifest / "package.json").write_text(
        json.dumps({"pi": {"skills": ["./.claude/skills/jumpkit"]}})
    )
    whole = root / "pkg-whole"
    deep = make_skill(whole / "a/b/deep")
    make_skill(whole / "node_modules/x/hidden")
    make_skill(whole / ".venv/y/hidden")
    pi_settings(
        root, {"source": "git:github.com/mattpocock/skills"}, str(manifest), str(whole), "npm:@x/y"
    )
    assert found(root) == [
        ("tdd", "skills", tdd),
        ("jumpkit", "pkg-manifest", jumpkit),
        ("deep", "pkg-whole", deep),
    ]


def test_missing_sources_add_nothing(root):
    (root / "home/.claude/plugins").mkdir(parents=True)
    (root / "home/.claude/plugins/installed_plugins.json").write_text("not json")
    pi_settings(root, "git:github.com/gone/away")
    assert found(root) == []


def test_resolve_name_first_source_wins(root):
    user = make_skill(root / "skills-a/s")
    make_skill(root / "skills-b/s")
    install_plugin(root, "p@m", "s")
    assert resolve(["s"], root, root / "cwd") == (user,)


def test_resolve_qualified_path_relative_and_dedupe(root):
    make_skill(root / "skills-a/s")
    plugin = install_plugin(root, "p@m", "s")
    absolute = make_skill(root / "elsewhere/abs")
    relative = make_skill(root / "base/rel")
    got = resolve(["p:s", str(absolute), "./rel", "p:s"], root / "base", root / "cwd")
    assert got == (plugin / "skills/s", absolute, relative)


def test_resolve_tilde_path(root):
    s = make_skill(root / "home/my/skill")
    assert resolve(["~/my/skill"], root, root / "cwd") == (s,)


def test_resolve_errors(root):
    install_plugin(root, "p@m", "s")
    with pytest.raises(SkillError, match="other:s, ghost, ./nope"):
        resolve(["other:s", "ghost", "./nope"], root, root / "cwd")


def test_folder_without_skill_md_is_not_a_skill(root):
    (root / "skills-a/s").mkdir()
    b = make_skill(root / "skills-b/s")
    assert resolve(["s"], root, root / "cwd") == (b,)
