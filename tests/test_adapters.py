import pytest

from jk import JkError
from jk.adapters import ADAPTERS, get_adapter


def test_unregistered_adapter():
    with pytest.raises(JkError, match="^no adapter for codex; available: claude, pi$"):
        get_adapter("codex")


@pytest.mark.parametrize("name", list(ADAPTERS))
def test_every_adapter_has_the_whole_interface(name):
    adapter = get_adapter(name)
    assert adapter.name == name and adapter.binary and adapter.probe
    assert set(adapter.schema.values()) <= {str, list}
    assert not {"description", "cwd", "skills", "context"} & set(adapter.schema)  # shared keys
    assert isinstance(adapter.user_skill_roots, tuple)
    assert isinstance(adapter.project_skill_roots, tuple)
    assert adapter.reset.startswith("/") and adapter.quit.startswith("/")
    for method in ("command", "validate", "parse_probe", "installed_skills", "choices"):
        assert callable(getattr(adapter, method))


def test_registry_order_is_the_skill_search_order():
    assert list(ADAPTERS) == ["claude", "pi"]


def test_reset_and_quit_commands():
    assert (get_adapter("pi").reset, get_adapter("claude").reset) == ("/new", "/clear")
    assert (get_adapter("pi").quit, get_adapter("claude").quit) == ("/quit", "/exit")
