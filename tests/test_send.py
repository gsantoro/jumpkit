"""jk send and jk reply against a fake Herdr: workspaces, panes and agents live in dicts, and
every call is kept."""

import io
import shlex
from pathlib import Path

import pytest
from conftest import make_profile

from jk import cli, herdr

SENDER = "w0:p9"  # the caller's pane


class FakeHerdr:
    def __init__(self):
        self.workspaces: list[dict] = []
        self.panes: dict[str, dict] = {}  # pane id -> workspace id and size
        self.agents: dict[str, dict] = {}  # pane id -> agent
        self.calls: list[tuple] = []
        self.start_status = "idle"  # what an agent started by `pane run` reports
        self.stubborn = False  # agents ignore their quit command

    # -- setup
    def workspace(self, label, size=(160, 50)):
        ws = f"w{len(self.workspaces) + 1}"
        self.workspaces.append({"workspace_id": ws, "label": label})
        self.panes[f"{ws}:p1"] = {"ws": ws, "w": size[0], "h": size[1]}
        return f"{ws}:p1"

    def add(self, name, kind="pi", status="idle", pane=None):
        pane = pane or f"w0:p{len(self.agents) + 10}"
        self.agents[pane] = {
            "pane_id": pane,
            "workspace_id": pane.split(":")[0],
            "agent": kind,
            "agent_status": status,
            "name": name,
            "agent_session": {"value": "s1"},
            "prompts": [],
        }
        return self.agents[pane]

    def find(self, target):
        return next((a for p, a in self.agents.items() if target in (p, a["name"])), None)

    # -- the herdr module's three functions
    def agent(self, target):
        return self.find(target)

    def run(self, *args):
        self.calls.append(args)
        return "the reply\n"

    def call(self, *args):
        self.calls.append(args)
        match args:
            case ("agent", "list"):
                return {"agents": list(self.agents.values())}
            case ("workspace", "list"):
                return {"workspaces": self.workspaces}
            case ("workspace", "create", *_):
                pane = self.workspace(args[args.index("--label") + 1])
                ws = pane.split(":")[0]
                return {"workspace": {"workspace_id": ws}, "tab": {"tab_id": f"{ws}:t1"},
                        "root_pane": {"pane_id": pane}}  # fmt: skip
            case ("pane", "list", "--workspace", ws):
                return {"panes": [{"pane_id": p} for p, v in self.panes.items() if v["ws"] == ws]}
            case ("pane", "layout", "--pane", pane):
                ws = self.panes[pane]["ws"]
                return {"layout": {"panes": [
                    {"pane_id": p, "rect": {"width": v["w"], "height": v["h"]}}
                    for p, v in self.panes.items() if v["ws"] == ws
                ]}}  # fmt: skip
            case ("tab", "create", "--workspace", ws, *_):
                new = f"{ws}:p{len(self.panes) + 1}"
                self.panes[new] = {"ws": ws, "w": 160, "h": 50}
                return {
                    "tab": {"tab_id": f"{ws}:t{len(self.panes)}"},
                    "root_pane": {"pane_id": new},
                }
            case ("pane", "split", pane, "--direction", direction, *_):
                old = self.panes[pane]
                key = "w" if direction == "right" else "h"
                old[key] //= 2
                new = f"{old['ws']}:p{len(self.panes) + 1}"
                self.panes[new] = dict(old)
                return {"pane": {"pane_id": new}}
            case ("pane", "run", pane, line):
                words = shlex.split(line)
                self.add(None, words[words.index("-H") + 1], self.start_status, pane)
            case ("pane", "close", pane):
                self.panes.pop(pane, None)
                self.agents.pop(pane, None)
            case ("workspace", "close", ws):
                self.workspaces = [w for w in self.workspaces if w["workspace_id"] != ws]
                for p in [p for p, v in self.panes.items() if v["ws"] == ws]:
                    del self.panes[p]
                    self.agents.pop(p, None)
            case ("agent", "rename", target, name):
                self.find(target)["name"] = name
            case ("agent", "prompt", target, text, *_):
                a = self.find(target)
                if a is None:
                    raise herdr.HerdrError("agent_not_found", f"agent target {target} not found")
                if a["agent_status"] == "blocked":
                    raise herdr.HerdrError("agent_blocked", "agent is blocked")
                a["prompts"].append(text)
                if text in ("/quit", "/exit") and not self.stubborn:
                    del self.agents[a["pane_id"]]
                if text in ("/new", "/clear"):  # a new session: Herdr forgets the name
                    a["agent_session"] = {"value": a["agent_session"]["value"] + "+"}
                    a["name"] = None
        return {}

    def did(self, *prefix):
        return [c for c in self.calls if c[: len(prefix)] == prefix]


@pytest.fixture
def fake(root, monkeypatch):
    f = FakeHerdr()
    for name in ("agent", "call", "run"):
        monkeypatch.setattr(herdr, name, getattr(f, name))
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    monkeypatch.setenv("HERDR_ENV", "1")
    monkeypatch.setenv("HERDR_PANE_ID", SENDER)
    monkeypatch.delenv("HERDR_WORKSPACE_ID", raising=False)
    notes = root / "notes"
    notes.mkdir()
    make_profile(root, "script-writer", f"skills: []\ncwd: {notes}")
    make_profile(root, "reviewer", "skills: []")
    make_profile(root, "reviewer", "skills: []", agent="claude")
    return f


def brief_path(err: str) -> Path:
    return Path(err.strip().splitlines()[-1].rsplit(": ", 1)[1])


# ------------------------------------------------------------------ checks before Herdr


def test_outside_herdr(fake, jk, monkeypatch):
    monkeypatch.delenv("HERDR_ENV")
    code, _, err = jk("send", "-p", "script-writer", "x")
    assert code == 1 and "Herdr" in err and fake.calls == []


def test_unknown_profile(fake, jk):
    code, _, err = jk("send", "-p", "ghost", "x")
    assert code == 1 and "no pi/openrouter profile 'ghost'" in err and fake.calls == []


@pytest.mark.parametrize("name", ["Notes.Old", "a" * 30])
def test_name_herdr_cannot_use(fake, root, jk, name):
    make_profile(root, name, "skills: []")
    code, _, err = jk("send", "-p", name, "x")
    assert code == 1 and "cannot name a Herdr agent" in err and fake.calls == []


def test_empty_brief(fake, jk):
    code, _, err = jk("send", "-p", "script-writer", "  ")
    assert code == 1 and "brief is empty" in err and fake.calls == []


# ------------------------------------------------------------------ starting instances


def test_send_inherits_sender_provider_without_fallback(fake, jk, monkeypatch):
    monkeypatch.setenv("JK_HARNESS", "pi")
    monkeypatch.setenv("JK_PROVIDER", "openai")
    code, _, err = jk("send", "-p", "script-writer", "x")
    assert code == 1 and "no pi/openai profile 'script-writer'" in err and not fake.calls
    code, _, _ = jk("send", "--provider", "openrouter", "-p", "script-writer", "x")
    assert code == 0 and fake.find("openrouter-script-writer") is not None


def test_send_uses_target_model_on_same_provider(fake, root, jk, monkeypatch):
    openai = root / "profiles/pi/openai/script-writer"
    openai.mkdir(parents=True)
    (openai / "profile.yaml").write_text("model: openai/gpt-6.1-terra\n")
    monkeypatch.setenv("JK_HARNESS", "pi")
    monkeypatch.setenv("JK_PROVIDER", "openai")
    code, _, _ = jk("send", "-p", "script-writer", "x")
    assert code == 0
    [run] = fake.did("pane", "run")
    assert "--provider openai -p script-writer" in run[-1]
    assert fake.find("openai-script-writer") is not None


def test_first_send_opens_the_profile_workspace(fake, root, jk):
    code, _, err = jk("send", "-p", "script-writer", "summarise <url>")
    assert code == 0
    [create] = fake.did("workspace", "create")
    assert create == (
        "workspace", "create", "--cwd", str(root / "notes"), "--label", "openrouter-script-writer", "--no-focus"
    )  # fmt: skip
    assert fake.did("tab", "rename") == [("tab", "rename", "w1:t1", "script-writer · notes")]
    [run] = fake.did("pane", "run")
    assert run == (
        "pane", "run", "w1:p1", "env -u JK_SESSION -u JK_CONFIG_OVERRIDES jk -H pi --provider openrouter -p script-writer"
    )  # fmt: skip
    worker = fake.find("openrouter-script-writer")
    assert worker["pane_id"] == "w1:p1"
    path = brief_path(err)
    assert path.parent == root / "cache/jk/briefs" and path.name.startswith(
        "openrouter-script-writer-"
    )
    assert worker["prompts"] == [f"Read {path} and do the task in it."]
    text = path.read_text()
    assert text.startswith("summarise <url>\n")
    assert text.rstrip().endswith(f'jk reply --to {SENDER} "<report>"')


def test_an_instance_opens_a_tab_in_the_callers_workspace(fake, root, jk, monkeypatch):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w0")
    code, _, _ = jk("send", "-p", "script-writer", "x")
    assert code == 0 and not fake.did("workspace", "create")
    [tab] = fake.did("tab", "create")
    assert tab == (
        "tab", "create", "--workspace", "w0", "--cwd", str(root / "notes"),
        "--label", "script-writer · notes",
    )  # fmt: skip
    assert fake.find("openrouter-script-writer")["pane_id"].startswith("w0:")


def test_an_instance_starts_in_the_callers_folder(fake, jk, tmp_path):
    fake.add("router", kind="claude", pane=SENDER)["cwd"] = str(tmp_path)
    code, _, _ = jk("send", "-p", "reviewer", "x")
    [create] = fake.did("workspace", "create")
    assert code == 0 and create[create.index("--cwd") + 1] == str(tmp_path)


def test_brief_from_stdin(fake, jk, monkeypatch):
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO("summarise <url>\n"))
    code, _, err = jk("send", "-p", "script-writer", "-")
    assert code == 0 and brief_path(err).read_text().startswith("summarise <url>\n")


def test_a_busy_instance_gets_a_tab_of_its_own(fake, jk):
    pane = fake.workspace("openrouter-script-writer")
    busy = fake.add("openrouter-script-writer", status="working", pane=pane)
    code, _, _ = jk("send", "-p", "script-writer", "x")
    [tab] = fake.did("tab", "create")
    assert code == 0 and tab[:3] == ("tab", "create", "--workspace")
    assert tab[tab.index("--label") + 1].startswith("script-writer 2 · ")
    assert not fake.did("workspace", "create") and not fake.did("pane", "split")
    assert busy["prompts"] == [] and len(fake.find("openrouter-script-writer-2")["prompts"]) == 1


def test_a_blocked_instance_is_named_and_skipped(fake, jk):
    blocked = fake.add("openrouter-script-writer", status="blocked")
    code, _, err = jk("send", "-p", "script-writer", "x")
    assert code == 0 and "openrouter-script-writer is waiting for an answer" in err
    assert blocked["prompts"] == [] and fake.find("openrouter-script-writer-2")["prompts"]


def test_the_other_agents_twin_keeps_its_name(fake, jk):
    twin = fake.add("anthropic-reviewer", "claude")
    code, _, _ = jk("send", "-H", "pi", "-p", "reviewer", "x")
    assert code == 0 and twin["prompts"] == []
    assert (
        fake.find("openrouter-reviewer")["agent"] == "pi"
        and fake.find("openrouter-reviewer")["prompts"]
    )


def test_instances_are_not_capped(fake, jk):
    for name in (
        "openrouter-script-writer",
        *(f"openrouter-script-writer-{i}" for i in range(2, 120)),
    ):
        fake.add(name, status="working")
    code, _, _ = jk("send", "-p", "script-writer", "x")
    assert code == 0 and fake.find("openrouter-script-writer-120")["prompts"]


def test_the_agent_never_becomes_ready(fake, jk):
    fake.start_status = "unknown"
    code, _, err = jk("--config", "send.start_timeout=0", "send", "-p", "script-writer", "x")
    assert code == 1 and "no ready agent in pane w1:p1" in err
    assert not fake.did("agent", "prompt")


def test_the_started_agent_asks_a_question_first(fake, jk):
    fake.start_status = "blocked"
    code, _, err = jk("send", "-p", "script-writer", "x")
    worker = fake.find("openrouter-script-writer")
    assert code == 1 and "waiting for an answer in its tab" in err
    assert worker is not None and worker["prompts"] == []


# ------------------------------------------------------------------ reusing instances


def test_an_idle_instance_is_reused(fake, jk):
    worker = fake.add("openrouter-script-writer")
    code, _, _ = jk("send", "-p", "script-writer", "x")
    assert code == 0 and len(worker["prompts"]) == 1
    assert not fake.did("workspace", "create") and not fake.did("pane", "split")


def test_an_idle_instance_in_another_workspace_is_not_used(fake, jk, monkeypatch):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w29")
    elsewhere = fake.add("openrouter-script-writer", pane="w2A:p1")
    code, _, _ = jk("send", "-p", "script-writer", "x")
    [tab] = fake.did("tab", "create")
    assert code == 0 and tab[3] == "w29" and elsewhere["prompts"] == []
    assert fake.find("openrouter-script-writer-2")["prompts"]


def test_the_lowest_idle_instance_wins(fake, jk):
    fake.add("openrouter-script-writer-3")
    fake.add("openrouter-script-writer", status="working")
    second = fake.add("openrouter-script-writer-2")
    jk("send", "-p", "script-writer", "x")
    assert len(second["prompts"]) == 1 and fake.find("openrouter-script-writer-3")["prompts"] == []


@pytest.mark.parametrize(("kind", "reset"), [("pi", "/new"), ("claude", "/clear")])
def test_fresh_resets_and_keeps_the_name(fake, jk, kind, reset):
    worker = fake.add(("openrouter" if kind == "pi" else "anthropic") + "-reviewer", kind)
    code, _, _ = jk("send", "-H", kind, "-p", "reviewer", "--fresh", "x")
    assert code == 0 and worker["prompts"][0] == reset and worker["prompts"][1].startswith("Read ")
    assert (
        worker["name"] == ("openrouter" if kind == "pi" else "anthropic") + "-reviewer"
        and worker["agent_session"]["value"] == "s1+"
    )


def test_fresh_never_resets_a_session_it_started(fake, jk):
    code, _, _ = jk("send", "-p", "script-writer", "--fresh", "x")
    prompts = fake.find("openrouter-script-writer")["prompts"]
    assert code == 0 and len(prompts) == 1 and prompts[0].startswith("Read ")


def test_wait_prints_the_reply_and_skips_the_footer(fake, jk):
    fake.add("openrouter-script-writer-2")
    code, out, err = jk("send", "-p", "script-writer", "--wait", "x")
    [prompt] = fake.did("agent", "prompt")
    assert code == 0 and prompt[2] == "openrouter-script-writer-2" and prompt[-1] == "--wait"
    assert out == "the reply\n" and brief_path(err).read_text() == "x"
    assert fake.calls[-1] == (
        "agent", "read", "openrouter-script-writer-2", "--source", "recent", "--lines", "40"
    )  # fmt: skip


# ------------------------------------------------------------------ jk reply


@pytest.fixture
def worker(fake, monkeypatch):
    """The replying side: script-writer in w0:p20, the sender in SENDER."""
    sender = fake.add("router", pane=SENDER)
    fake.add("openrouter-script-writer", pane="w0:p20")
    monkeypatch.setenv("HERDR_PANE_ID", "w0:p20")
    return sender


def test_reply_reaches_the_sender(worker, jk):
    code, _, err = jk("reply", "--to", SENDER, "wrote 40-knowledge/videos/x.md")
    path = brief_path(err)
    assert code == 0 and path.read_text() == "wrote 40-knowledge/videos/x.md"
    assert path.name.startswith("reply-openrouter-script-writer-")
    assert worker["prompts"] == [f"Reply from openrouter-script-writer: read {path}"]


def test_reply_to_a_working_sender(worker, jk):
    worker["agent_status"] = "working"
    code, _, _ = jk("reply", "--to", SENDER, "done")
    assert code == 0 and len(worker["prompts"]) == 1


def test_reply_names_the_pane_when_the_worker_has_no_name(worker, fake, jk):
    fake.find("w0:p20")["name"] = None
    jk("reply", "--to", SENDER, "done")
    assert worker["prompts"][0].startswith("Reply from w0:p20: read ")


@pytest.mark.parametrize("status", ["gone", "blocked"])
def test_a_reply_that_cannot_be_delivered_is_kept(worker, fake, jk, status):
    if status == "gone":
        del fake.agents[SENDER]
    else:
        worker["agent_status"] = "blocked"
    code, _, err = jk("reply", "--to", SENDER, "done")
    assert code == 1 and f"could not reach the sender in pane {SENDER}" in err
    kept = Path(err.split("the report is in ")[1].strip())
    assert kept.read_text() == "done"


def test_reply_outside_herdr_or_empty(worker, fake, jk, monkeypatch):
    code, _, err = jk("reply", "--to", SENDER, " ")
    assert code == 1 and "report is empty" in err
    monkeypatch.delenv("HERDR_ENV")
    code, _, err = jk("reply", "--to", SENDER, "done")
    assert code == 1 and "Herdr" in err and worker["prompts"] == []


# ------------------------------------------------------------------ jk close


def two_instances(fake, second="done"):
    """The workspace script-writer: script-writer in p1 (left), script-writer-2 in p2 (right)."""
    p1 = fake.workspace("openrouter-script-writer")
    fake.call("pane", "split", p1, "--direction", "right", "--cwd", "/x", "--no-focus")
    first = fake.add("openrouter-script-writer", status="working", pane=p1)
    fake.add("openrouter-script-writer-2", status=second, pane="w1:p2")
    fake.calls.clear()
    return first


@pytest.fixture(autouse=True)
def _here(request, fake, monkeypatch):
    """jk close acts on the caller's workspace: w1 for these tests, unless one sets its own."""
    if "close" in request.node.name or "quit" in request.node.name:
        monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")


def test_close_ends_finished_instances_only(fake, jk):
    first = two_instances(fake)
    code, _, err = jk("close", "-p", "script-writer")
    assert code == 0 and "closed openrouter-script-writer-2 (pane w1:p2)" in err
    assert fake.did("agent", "prompt") == [("agent", "prompt", "w1:p2", "/quit")]
    assert fake.did("pane", "close") == [("pane", "close", "w1:p2")]
    assert fake.find("openrouter-script-writer") is first and first["prompts"] == []
    assert not fake.did("workspace", "close")


def test_close_closes_an_emptied_workspace(fake, jk):
    first = two_instances(fake)
    first["agent_status"] = "done"
    code, _, err = jk("close", "-p", "script-writer")
    assert code == 0 and "closed workspace openrouter-script-writer (2 finished)" in err
    assert fake.did("workspace", "close") == [("workspace", "close", "w1")]
    assert not fake.did("pane", "close") and fake.workspaces == []


def test_close_everything_but_the_caller_and_strangers(fake, jk):
    fake.add("router", status="idle", pane=SENDER)  # the caller
    fake.add("random", status="idle")  # not an instance of any profile
    claude = fake.add("anthropic-reviewer", "claude", status="done")
    code, _, _ = jk("close", "--workspace", "w0")
    assert code == 0 and fake.did("agent", "prompt") == [
        ("agent", "prompt", claude["pane_id"], "/exit")
    ]
    assert fake.find("router") and fake.find("random") and fake.find("anthropic-reviewer") is None


def test_close_never_leaves_the_current_workspace(fake, jk):
    fake.add("openrouter-script-writer", status="idle", pane="w1:p5")
    other = fake.add("openrouter-script-writer-2", status="idle", pane="w2:p5")
    code, _, _ = jk("close", "-p", "script-writer")
    assert (
        code == 0
        and fake.find("openrouter-script-writer") is None
        and fake.find("openrouter-script-writer-2") is other
    )
    assert other["prompts"] == []


def test_close_all_workspaces_is_explicit(fake, jk):
    fake.add("openrouter-script-writer", status="idle", pane="w1:p5")
    fake.add("openrouter-script-writer-2", status="idle", pane="w2:p5")
    code, _, _ = jk("close", "-p", "script-writer", "--all-workspaces")
    assert code == 0 and len(fake.did("pane", "close")) == 2


def test_close_without_a_workspace_refuses(fake, jk, monkeypatch):
    monkeypatch.delenv("HERDR_WORKSPACE_ID")
    fake.add("openrouter-script-writer", status="idle")
    code, _, err = jk("close", "-p", "script-writer")
    assert code == 1 and "--all-workspaces" in err and not fake.did("agent", "prompt")


def test_close_with_nothing_finished(fake, jk):
    fake.add("openrouter-script-writer", status="working")
    code, _, err = jk("close", "-p", "script-writer")
    assert code == 0 and "no finished instances" in err and not fake.did("pane", "close")


def test_an_agent_that_will_not_quit_is_closed_with_its_pane(fake, jk):
    fake.stubborn = True
    fake.add("openrouter-script-writer", status="idle", pane="w1:p30")
    code, _, _ = jk("--config", "send.start_timeout=0", "close", "-p", "script-writer")
    assert code == 0 and fake.did("pane", "close") == [("pane", "close", "w1:p30")]


def test_close_outside_herdr(fake, jk, monkeypatch):
    fake.add("openrouter-script-writer", status="idle")
    monkeypatch.delenv("HERDR_ENV")
    code, _, err = jk("close")
    assert code == 1 and "Herdr" in err and fake.calls == []


def test_title_renames_the_callers_workspace(fake, jk, monkeypatch):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w0")
    code, _, _ = jk("send", "-p", "script-writer", "--title", "  Q3   pricing\nreview ", "x")
    assert code == 0 and fake.did("workspace", "rename") == [
        ("workspace", "rename", "w0", "Q3 pricing review")
    ]


def test_a_second_instance_tab_carries_its_number():
    from jk import herdr

    assert herdr.tab_label("reviewer", 1, "notes") == "reviewer · notes"
    assert herdr.tab_label("reviewer", 2, "notes") == "reviewer 2 · notes"
