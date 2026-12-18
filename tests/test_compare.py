import json
import os
import time

import pytest

from jk import compare

CAT = {
    "anthropic/claude-sonnet-5.5": {
        "prompt": "0.000002",
        "completion": "0.00001",
        "input_cache_read": "0.0000002",
        "input_cache_write": "0.0000025",
    }
}


def transcript(path, prompt, turns):
    rows = [{"type": "user", "message": {"content": prompt}}]
    for i in range(turns):
        rows.append(
            {
                "type": "assistant",
                "uuid": f"u{i}",
                "message": {
                    "id": f"m{i}",
                    "model": "claude-sonnet-5-5",
                    "usage": {
                        "input_tokens": 2,
                        "cache_read_input_tokens": 1000 * i,
                        "cache_creation_input_tokens": 500,
                        "output_tokens": 100,
                    },
                },
            }
        )
        rows.append(rows[-1])  # a repeated record must not double-count
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in rows))


def test_session_stats(tmp_path):
    f = tmp_path / "p" / "s1.jsonl"
    transcript(f, "hello", 3)
    st = compare.session_stats(f, CAT)
    assert (st.turns, st.first_context, st.peak_context, st.output_tokens) == (3, 502, 2502, 300)
    expect = 3 * (2 * 2e-6 + 100 * 1e-5 + 500 * 2.5e-6) + (0 + 1000 + 2000) * 2e-7
    assert st.cost == pytest.approx(expect, abs=1e-4)
    assert not st.unpriced


def test_unpriced_model_is_flagged(tmp_path):
    f = tmp_path / "p" / "s.jsonl"
    transcript(f, "x", 1)
    assert compare.session_stats(f, {}).unpriced


def test_transcripts_only_since(tmp_path):
    old, new = tmp_path / "p" / "old.jsonl", tmp_path / "p" / "new.jsonl"
    transcript(old, "a", 1)
    transcript(new, "b", 1)
    os.utime(old, (time.time() - 100, time.time() - 100))
    assert compare.transcripts(time.time() - 10, tmp_path) == [new]


def test_is_ours():
    worker = compare.Stats("a", first_prompt="Read /h/.cache/jk/briefs/dev-1.md and do it")
    router = compare.Stats("b", first_prompt="Summarise the README please")
    other = compare.Stats("c", first_prompt="unrelated chat")
    prompts = ["Summarise the README please"]
    assert [compare.is_ours(s, prompts) for s in (worker, router, other)] == [True, True, False]


def test_load_tasks(tmp_path):
    f = tmp_path / "t.yaml"
    f.write_text("- id: a\n  prompt: do a\n- do b\n")
    assert compare.load_tasks(f) == [{"id": "a", "prompt": "do a"}, {"id": "t2", "prompt": "do b"}]
    f.write_text("[]")
    with pytest.raises(SystemExit):
        compare.load_tasks(f)


def test_choose_router_never_assumes(monkeypatch):
    monkeypatch.setattr(compare, "jk_profiles", lambda: ["alpha", "beta"])
    assert compare.choose_router("beta") == "beta"
    with pytest.raises(SystemExit):
        compare.choose_router("missing")
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    with pytest.raises(SystemExit):
        compare.choose_router(None)


def test_report_side_by_side(tmp_path):
    for name, cost in (("plain", 1.5), ("jk", 1.0)):
        st = compare.Stats("s", turns=4, first_context=30000, peak_context=90000, cost=cost)
        (tmp_path / f"{name}.json").write_text(
            json.dumps({"sessions": [st.__dict__], "answers": [{"id": "t1", "answer": "x"}]})
        )
    text = compare.report(tmp_path)
    assert "| cost (USD, list prices) | 1.5 | 1.0 |" in text
    assert "| t1 |  |  |" in text
