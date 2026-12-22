"""Every test runs against a fake home: profiles, skills, config, cache and agent files all
live under tmp_path, so nothing on the real machine is read or written."""

import json
import sys
from pathlib import Path

import pytest

from jk import cli, config, prices, profile


@pytest.fixture
def root(tmp_path, monkeypatch) -> Path:
    """tmp_path holds: home/ (HOME), cwd/ (the working directory), profiles/ (JK_PROFILES),
    skills-a/ and skills-b/ (JK_SKILL_ROOTS), cache/ (XDG_CACHE_HOME), config.yaml (JK_CONFIG,
    absent until a test writes it)."""
    for d in ("home", "cwd", "profiles", "skills-a", "skills-b"):
        (tmp_path / d).mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path / "cwd")
    monkeypatch.setenv("JK_PROFILES", str(tmp_path / "profiles"))
    monkeypatch.setenv("JK_SKILL_ROOTS", f"{tmp_path / 'skills-a'}:{tmp_path / 'skills-b'}")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("JK_CONFIG", str(tmp_path / "config.yaml"))
    monkeypatch.setenv("SHELL", "/bin/zsh")
    for var in (
        "JK_SESSION",
        "JK_HARNESS",
        "JK_PROVIDER",
        config.OVERRIDES_ENV,
        "_JK_COMPLETE",
        "_TYPER_COMPLETE_ARGS",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(config, "_overrides", {})
    monkeypatch.setattr(prices, "_fetch", dict)  # no network: a test writes prices.json
    catalog = frozenset(
        model for choices in config.get("allowed_models.pi").values() for model in choices
    ) | {"openai/gpt-6.1-sol", "openrouter/another"}
    monkeypatch.setattr(profile, "pi_models", lambda: catalog)
    # Most tests exercise explicit OpenRouter fixtures, not the shipped default route.
    write_config(tmp_path, "default_provider:\n  pi: openrouter\n")
    return tmp_path


def make_skill(folder: Path) -> Path:
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(f"---\nname: {folder.name}\n---\n")
    return folder


def make_profile(
    root: Path, name: str, yaml: str = "", prompt: str | None = None, agent: str = "pi"
) -> Path:
    provider = {"pi": "openrouter", "claude": "anthropic"}[agent]
    folder = root / "profiles" / agent / provider / name
    folder.mkdir(parents=True)
    (folder / "profile.yaml").write_text(
        yaml
        if "model:" in yaml or yaml.lstrip().startswith("-")
        else yaml
        + f"\nmodel: {('openrouter/deepseek/deepseek-v4.1-flash' if agent == 'pi' else 'claude-sonnet-5-5')}\n"
    )
    if prompt is not None:
        (folder / "AGENTS.md").write_text(prompt)
    return folder


def write_config(root: Path, text: str) -> None:
    if "default_provider:" not in text and not text.lstrip().startswith("-"):
        text = "default_provider:\n  pi: openrouter\n" + text
    (root / "config.yaml").write_text(text)


def claude_json(root: Path, data: dict) -> None:
    (root / "home/.claude.json").write_text(json.dumps(data))


def install_plugin(
    root: Path, plugin_id: str, skill: str | None = None, declare: dict | None = None
) -> Path:
    """A Claude Code plugin in installed_plugins.json; returns its install folder."""
    path = root / "plugins" / plugin_id
    path.mkdir(parents=True)
    if skill:
        make_skill(path / "skills" / skill)
    registry = root / "home/.claude/plugins/installed_plugins.json"
    registry.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(registry.read_text()) if registry.exists() else {"plugins": {}}
    entry = {"scope": "user", "installPath": str(path)}
    if declare:
        entry["entryDeclarations"] = declare
    data["plugins"][plugin_id] = [entry]
    registry.write_text(json.dumps(data))
    return path


def pi_settings(root: Path, *sources) -> None:
    f = root / "home/.pi/agent/settings.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"packages": list(sources)}))


class TTY:
    def isatty(self):
        return True


class Answer:
    def __init__(self, value):
        self.value = value

    def ask(self):
        return self.value


@pytest.fixture
def answers(monkeypatch):
    """Fake questionary: each question is answered by the first matching message prefix.
    Returns the list of questions asked."""
    asked: list[str] = []
    table: dict = {}

    def question(message, *args, **kwargs):
        asked.append(message)
        for prefix, value in table.items():
            if message.startswith(prefix):
                return Answer(value)
        raise AssertionError(f"unexpected question: {message}")

    for kind in ("text", "select", "path", "checkbox", "confirm"):
        monkeypatch.setattr(cli.questionary, kind, question)
    monkeypatch.setattr(cli.sys, "stdin", TTY())

    def set_answers(mapping: dict) -> list[str]:
        table.clear()
        table.update(mapping)
        return asked

    return set_answers


@pytest.fixture
def jk(capsys):
    """Run the CLI: jk(*args) -> (exit code, stdout, stderr)."""

    def run(*args: str):
        code = cli.main(list(args))
        out = capsys.readouterr()
        return code, out.out, out.err

    return run


@pytest.fixture
def complete(monkeypatch, capsys):
    """What zsh completion offers for a command line, as a list of values."""

    def run(line: str) -> list[str]:
        monkeypatch.setenv("_JK_COMPLETE", "complete_zsh")
        monkeypatch.setenv("_TYPER_COMPLETE_ARGS", line)
        with pytest.raises(SystemExit):
            cli.main([])
        out = capsys.readouterr().out
        monkeypatch.delenv("_JK_COMPLETE")
        # _arguments '*: :(("value":"help" "value2"))'
        import re

        return re.findall(r'"((?:[^"\\]|\\.)*)"(?::"(?:[^"\\]|\\.)*")?', out)

    return run


PYTHON = sys.executable
