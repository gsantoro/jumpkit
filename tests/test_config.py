import pytest
from conftest import write_config

from jk import JkError, config
from jk.profile import ProfileError, allowed_model, profiles_root


def test_defaults(root):
    assert config.get("default_harness") == "pi"
    assert config.get("measure.timeout") == 180
    assert config.get("completion.zsh") == "~/.zfunc/_jk"


@pytest.mark.parametrize(
    "model",
    ["gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.1-terra", "gpt-6-luna"],
)
def test_latest_openai_variants_are_allowed(root, model):
    allowed_model("pi", "openai", f"openai/{model}")
    with pytest.raises(ProfileError, match="not allowed"):
        allowed_model("pi", "openrouter", f"openai/{model}")


@pytest.mark.parametrize("model", ["gpt-6-sol", "gpt-6-cyber", "gpt-5.6-cyber"])
def test_default_openai_allowlist_excludes_legacy_sol_and_cyber(root, model):
    with pytest.raises(ProfileError, match="not allowed"):
        allowed_model("pi", "openai", f"openai/{model}")


def test_allowed_model_is_exact_and_route_bound(root):
    allowed_model("pi", "openrouter", "openrouter/deepseek/deepseek-v4.1-flash")
    with pytest.raises(ProfileError, match="not allowed"):
        allowed_model("pi", "openrouter", "openai/gpt-6-sol")
    write_config(
        root, "allowed_models:\n  pi:\n    openai: [openrouter/deepseek/deepseek-v4.1-flash]\n"
    )
    with pytest.raises(ProfileError, match="different provider"):
        allowed_model("pi", "openai", "openrouter/deepseek/deepseek-v4.1-flash")
    write_config(root, "allowed_models:\n  pi:\n    openai: []\n")
    with pytest.raises(ProfileError, match="no allowed models"):
        allowed_model("pi", "openai", "openai/gpt-6-sol")
    with pytest.raises(ProfileError, match="no allowed models"):
        allowed_model("pi", "missing", "openai/gpt-6-sol")


@pytest.mark.parametrize("model", ["claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-5-5"])
def test_claude_models_are_allowed_by_default(root, model):
    allowed_model("claude", "anthropic", model)


def test_user_config_changes_provider_and_replaces_allowlist(root):
    write_config(
        root,
        "default_provider:\n  pi: openai\nallowed_models:\n  pi:\n    openai: [openai/gpt-6.1-sol]\n",
    )
    assert config.get("default_harness") == "pi"
    assert config.get("default_provider.pi") == "openai"
    assert config.get("allowed_models.pi.openai") == ["openai/gpt-6.1-sol"]
    allowed_model("pi", "openai", "openai/gpt-6.1-sol")
    assert config.get("allowed_models.claude.anthropic") == [
        "claude-sonnet-5-5",
        "claude-haiku-5-5",
        "claude-opus-5-5",
    ]


def test_user_file_overrides_key_by_key(root):
    write_config(root, "default_harness: claude\nprofiles:\n  bundled: /b\n")
    assert config.get("default_harness") == "claude"
    assert config.get("profiles.bundled") == "/b"
    assert config.get("profiles.root") == "~/.config/jk/profiles"  # kept


@pytest.mark.parametrize(
    "text, err",
    [
        ("bogus: 1", "unknown key 'bogus'"),
        ("profiles:\n  nope: x", "unknown key 'profiles.nope'"),
        ("measure:\n  timeout: soon", "'measure.timeout' must be a int"),
        ("profiles: x", "'profiles' must be a mapping"),
        ("- a", "must be a mapping"),
    ],
)
def test_bad_user_file(root, text, err):
    write_config(root, text)
    with pytest.raises(JkError, match=err):
        config.settings()


def test_overrides_beat_file_and_env(root, monkeypatch):
    write_config(root, "default_harness: claude\n")
    config.set_overrides(["default_harness=pi", "profiles.root=/x", "skills.roots=/a,/b"])
    assert config.get("default_harness") == "pi"
    assert profiles_root().as_posix() == "/x"  # JK_PROFILES is set, --config wins
    assert config.get("skills.roots") == ["/a", "/b"]


def test_override_types_and_errors(root):
    config.set_overrides(["measure.timeout=5"])
    assert config.get("measure.timeout") == 5
    for bad, err in [
        ("nope=1", "unknown key"),
        ("measure.timeout=x", "takes a number"),
        ("default_harness", "use KEY=VALUE"),
        ("profiles=x", "unknown key"),  # only leaves are settable
    ]:
        with pytest.raises(JkError, match=err):
            config.set_overrides([bad])


def test_overrides_reach_child_processes_through_env(root, monkeypatch):
    monkeypatch.setenv(config.OVERRIDES_ENV, '{"default_harness": "claude"}')
    assert config.get("default_harness") == "claude"


def test_paths_and_cache(root, monkeypatch):
    assert config.path("{checkout}/x") == config.CHECKOUT / "x"
    assert config.path("~/y") == root / "home/y"
    assert config.cache_dir() == root / "cache/jk"  # XDG_CACHE_HOME
    monkeypatch.delenv("XDG_CACHE_HOME")
    assert config.cache_dir() == root / "home/.cache/jk"


def test_leaves_list_every_setting(root):
    keys = config.leaves()
    assert {"default_harness", "profiles.root", "skill.dest", "completion.fish"} <= set(keys)
    assert "profiles" not in keys
