"""The herdr wrapper against a fake `herdr` on PATH."""

import pytest

from jk import JkError, herdr

FAKE = """#!/bin/sh
case "$*" in
  "agent get ok") echo '{"id":"x","result":{"agent":{"agent":"pi","agent_status":"idle"}}}' ;;
  "agent get gone") echo '{"error":{"code":"agent_not_found","message":"agent target gone not found"}}' >&2; exit 1 ;;
  "agent prompt busy x") echo '{"error":{"code":"agent_blocked","message":"agent is blocked"}}'; exit 1 ;;
  "agent read ok") echo 'plain text' ;;
  "pane run p cmd") ;;
  *) echo 'usage: herdr ...' >&2; exit 2 ;;
esac
"""


@pytest.fixture
def fake_herdr(tmp_path, monkeypatch):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "herdr").write_text(FAKE)
    (bin_ / "herdr").chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_))


def test_call_returns_the_result(fake_herdr):
    assert herdr.call("agent", "get", "ok") == {"agent": {"agent": "pi", "agent_status": "idle"}}


def test_call_of_a_silent_command(fake_herdr):
    assert herdr.call("pane", "run", "p", "cmd") == {}


def test_run_returns_plain_text(fake_herdr):
    assert herdr.run("agent", "read", "ok") == "plain text\n"


def test_agent_not_found_is_none(fake_herdr):
    assert herdr.agent("gone") is None and herdr.agent("ok")["agent_status"] == "idle"


def test_json_error_on_either_stream(fake_herdr):
    with pytest.raises(herdr.HerdrError, match="^herdr: agent is blocked$") as e:
        herdr.run("agent", "prompt", "busy", "x")
    assert e.value.code == "agent_blocked"


def test_plain_error(fake_herdr):
    with pytest.raises(herdr.HerdrError, match="usage: herdr"):
        herdr.run("nonsense")


def test_no_herdr(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(JkError, match="herdr not found on PATH"):
        herdr.run("agent", "list")
