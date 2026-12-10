"""Checks for the jumpkit skill's catalog comparison script."""

import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "latest_models", Path(__file__).parents[1] / ".claude/skills/jumpkit/latest_models.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_latest_is_selected_per_exact_variant_and_provider():
    catalog = """provider model context
openai gpt-6-luna 1
openai gpt-6.1-sol 1
openai gpt-6-sol 1
openai gpt-6.2-sol 1
openai gpt-6.2-sol-healthcare 1
openai gpt-6.10-terra 1
openai gpt-6.2-terra 1
openai-codex gpt-6.2-luna 1
"""
    assert module.latest_models(catalog, "openai") == [
        "openai/gpt-6-luna",
        "openai/gpt-6.2-sol",
        "openai/gpt-6.2-sol-healthcare",
        "openai/gpt-6.10-terra",
    ]
    assert module.latest_models(catalog, "missing") == []
