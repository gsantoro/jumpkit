import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from jk import config, profile

# Keep access to the real reader: the isolated root fixture replaces the public lookup.
read_catalog = profile.pi_models.__wrapped__
HEADER = "provider model context max-out thinking images\n"


def test_catalog_reads_exact_provider_ids(monkeypatch):
    def run(command, **kwargs):
        assert command == ["pi", "--list-models"]
        assert kwargs == {"capture_output": True, "text": True, "check": True, "timeout": 30}
        return SimpleNamespace(stdout=HEADER + "openai gpt-6-luna 272K 128K yes yes\n")

    monkeypatch.setattr(subprocess, "run", run)
    assert read_catalog() == {"openai/gpt-6-luna"}


@pytest.mark.parametrize("output", ["", "No models available", HEADER, HEADER + "broken row\n"])
def test_bad_catalog_fails_closed(monkeypatch, output):
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=output))
    with pytest.raises(profile.ProfileError, match="invalid pi model catalog"):
        read_catalog()


@pytest.mark.parametrize(
    "error",
    [
        FileNotFoundError(),
        subprocess.CalledProcessError(1, "pi"),
        subprocess.TimeoutExpired("pi", 30),
    ],
)
def test_unreadable_catalog_fails_closed(monkeypatch, error):
    def run(*args, **kwargs):
        raise error

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(profile.ProfileError, match="cannot read pi model catalog"):
        read_catalog()


@pytest.mark.parametrize("catalog", [set(), {"openai-codex/gpt-6-luna"}])
def test_allowed_but_absent_or_wrong_provider_is_rejected(root, monkeypatch, catalog):
    monkeypatch.setattr(profile, "pi_models", lambda: catalog)
    with pytest.raises(profile.ProfileError, match="unavailable"):
        profile.allowed_model("pi", "openai", "openai/gpt-6-luna")


def test_openai_defaults(root, jk, monkeypatch):
    (root / "config.yaml").unlink()
    assert config.get("default_provider.pi") == "openai"
    assert "openai-codex" not in config.get("allowed_models.pi")
    assert config.get("models.pi")[0].startswith("openai/")

    # A minimal isolated profile proves the default CLI route without depending on local skills.
    monkeypatch.setenv("JK_PROFILES", str(root / "profiles"))
    folder = root / "profiles/pi/openai/code"
    folder.mkdir(parents=True)
    (folder / "profile.yaml").write_text("model: openai/gpt-6.1-terra\n")
    code, out, err = jk("-p", "code", "--dry-run")
    assert code == 0, err
    assert "--model openai/gpt-6.1-terra" in out


@pytest.mark.parametrize(
    "override", [(), ("-m", "openai/gpt-6-luna"), ("--set", "model=openai/gpt-6-luna")]
)
def test_dry_run_rejects_unavailable_models(root, jk, monkeypatch, override):
    folder = root / "profiles/pi/openai/code"
    folder.mkdir(parents=True)
    (folder / "profile.yaml").write_text("model: openai/gpt-6.1-terra\n")
    monkeypatch.setattr(profile, "pi_models", frozenset)
    code, out, err = jk("--provider", "openai", "-p", "code", "--dry-run", *override)
    assert code == 1 and not out and "unavailable" in err


@pytest.mark.parametrize(
    "args",
    [
        ("new", "fresh", "-H", "pi", "--provider", "openai", "-d", "test", "-y"),
        ("send", "-p", "code", "--provider", "openai", "test"),
        ("measure", "-H", "pi", "--provider", "openai", "code"),
    ],
)
def test_other_entry_points_reject_unavailable_models(root, jk, monkeypatch, args):
    from jk import cli

    folder = root / "profiles/pi/openai/code"
    folder.mkdir(parents=True)
    (folder / "profile.yaml").write_text("model: openai/gpt-6.1-terra\n")
    monkeypatch.setattr(profile, "pi_models", frozenset)
    monkeypatch.setattr(cli, "_need_herdr", lambda action: None)
    code, out, err = jk(*args)
    assert code == 1 and "unavailable" in out + err
    assert not (root / "profiles/pi/openai/fresh").exists()


def test_the_example_profile_is_valid(root):
    (root / "config.yaml").unlink()  # the shipped defaults: the example must pass them as they are
    example = Path(__file__).resolve().parents[1] / "examples/profiles/claude/anthropic/example"
    conf = profile.read_config(example, "claude")
    assert conf["name"] == "example" and (example / "AGENTS.md").is_file()
    profile.allowed_model("claude", "anthropic", conf["model"])
