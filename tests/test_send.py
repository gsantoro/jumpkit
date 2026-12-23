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

    def add(self, profile, kind="pi", status="idle", pane=None):
        """An agent of `profile`, named as jk names it; None for an unnamed one."""
        pane = pane or f"w0:p{len(self.agents) + 10}"
        self.agents[pane] = {
            "pane_id": pane,
            "workspace_id": pane.split(":")[0],
            "agent": kind,
            "agent_status": status,
            "name": profile and f"{pane.replace(':', '-')}-{profile}",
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
    assert code == 0 and fake.find("w1-p1-script-writer") is not None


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
    assert fake.find("w1-p1-script-writer") is not None


def test_first_send_opens_the_profile_workspace(fake, root, jk):
    code, _, err = jk("send", "-p", "script-writer", "summarise <url>")
    assert code == 0
    [create] = fake.did("workspace", "create")
    assert create == (
        "workspace", "create", "--cwd", str(root / "notes"), "--label", "script-writer", "--no-focus"
    )  # fmt: skip
    assert fake.did("tab", "rename") == [("tab", "rename", "w1:t1", "summarise <url>")]
    [run] = fake.did("pane", "run")
    assert run == (
        "pane", "run", "w1:p1", "env -u JK_SESSION -u JK_CONFIG_OVERRIDES JK_NO_REGISTER=1 jk -H pi --provider openrouter -p script-writer"
    )  # fmt: skip
    worker = fake.find("w1-p1-script-writer")
    assert worker["pane_id"] == "w1:p1"
    path = brief_path(err)
    assert path.parent == root / "cache/jk/briefs" and path.name.startswith("w1-p1-script-writer-")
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
        "--label", "x",
    )  # fmt: skip
    assert fake.find("w0-p1-script-writer")["pane_id"].startswith("w0:")


def test_the_tab_takes_the_title_when_given(fake, jk, monkeypatch):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w0")
    code, _, _ = jk("send", "-p", "script-writer", "--title", "Q3 pricing review", "x")
    [tab] = fake.did("tab", "create")
    assert code == 0 and tab[tab.index("--label") + 1] == "Q3 pricing review"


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
    pane = fake.workspace("script-writer")
    busy = fake.add("script-writer", status="working", pane=pane)
    code, _, _ = jk("send", "-p", "script-writer", "x")
    [tab] = fake.did("tab", "create")
    assert code == 0 and tab[:3] == ("tab", "create", "--workspace")
    assert tab[tab.index("--label") + 1] == "x 2"
    assert not fake.did("workspace", "create") and not fake.did("pane", "split")
    assert busy["prompts"] == [] and len(fake.find("w1-p2-script-writer")["prompts"]) == 1


def test_a_blocked_instance_is_named_and_skipped(fake, jk):
    blocked = fake.add("script-writer", status="blocked")
    code, _, err = jk("send", "-p", "script-writer", "x")
    assert code == 0 and "w0-p10-script-writer is waiting for an answer" in err
    assert blocked["prompts"] == [] and fake.find("w1-p1-script-writer")["prompts"]


def test_the_other_agents_twin_keeps_its_name(fake, jk):
    twin = fake.add("reviewer", "claude")
    code, _, _ = jk("send", "-H", "pi", "-p", "reviewer", "x")
    assert code == 0 and twin["prompts"] == []
    assert fake.find("w1-p1-reviewer")["agent"] == "pi" and fake.find("w1-p1-reviewer")["prompts"]


def test_instances_are_not_capped(fake, jk):
    for _ in range(119):
        fake.add("script-writer", status="working")
    code, _, _ = jk("send", "-p", "script-writer", "x")
    assert code == 0 and fake.find("w1-p1-script-writer")["prompts"]


def test_the_agent_never_becomes_ready(fake, jk):
    fake.start_status = "unknown"
    code, _, err = jk("--config", "send.start_timeout=0", "send", "-p", "script-writer", "x")
    assert code == 1 and "no ready agent in pane w1:p1" in err
    assert not fake.did("agent", "prompt")


def test_the_started_agent_asks_a_question_first(fake, jk):
    fake.start_status = "blocked"
    code, _, err = jk("send", "-p", "script-writer", "x")
    worker = fake.find("w1-p1-script-writer")
    assert code == 1 and "waiting for an answer in its tab" in err
    assert worker is not None and worker["prompts"] == []


# ------------------------------------------------------------------ reusing instances


def test_an_idle_instance_is_reused(fake, jk):
    worker = fake.add("script-writer")
    code, _, _ = jk("send", "-p", "script-writer", "x")
    assert code == 0 and len(worker["prompts"]) == 1
    assert not fake.did("workspace", "create") and not fake.did("pane", "split")


def test_an_idle_instance_in_another_workspace_is_not_used(fake, jk, monkeypatch):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w29")
    elsewhere = fake.add("script-writer", pane="w2A:p1")
    code, _, _ = jk("send", "-p", "script-writer", "x")
    [tab] = fake.did("tab", "create")
    assert code == 0 and tab[3] == "w29" and elsewhere["prompts"] == []
    assert fake.find("w29-p1-script-writer")["prompts"]


def test_the_first_idle_instance_wins(fake, jk):
    fake.add("script-writer", status="working")
    first, second = fake.add("script-writer"), fake.add("script-writer")
    jk("send", "-p", "script-writer", "x")
    assert len(first["prompts"]) == 1 and second["prompts"] == []


@pytest.mark.parametrize(("kind", "quit_"), [("pi", "/quit"), ("claude", "/exit")])
def test_close_then_send_starts_a_new_instance(fake, jk, monkeypatch, kind, quit_):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w0")
    old = fake.add("reviewer", kind, status="done", pane="w0:p30")
    assert jk("close", "-H", kind, "-p", "reviewer")[0] == 0
    code, _, err = jk("send", "-H", kind, "-p", "reviewer", "x")
    assert code == 0, err
    new = fake.find("w0-p1-reviewer")
    assert old["prompts"] == [quit_] and new is not old and len(new["prompts"]) == 1


def test_cwd_starts_the_agent_in_that_folder(fake, jk, monkeypatch, tmp_path):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w0")
    work = tmp_path / "work tree"
    work.mkdir()
    elsewhere = fake.add("reviewer")  # idle, but not in that folder
    code, _, err = jk("send", "-p", "reviewer", "-C", str(work), "x")
    assert code == 0, err
    assert elsewhere["prompts"] == [] and fake.find("w0-p1-reviewer")["prompts"]
    (tab,) = fake.did("tab", "create")
    assert tab[tab.index("--cwd") + 1] == str(work)
    (run,) = fake.did("pane", "run")
    assert shlex.split(run[-1])[-2:] == ["-C", str(work)]


def test_cwd_reuses_the_idle_instance_in_that_folder(fake, jk, monkeypatch, tmp_path):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w0")
    other, there = fake.add("reviewer"), fake.add("reviewer")
    there["cwd"] = str(tmp_path)
    assert jk("send", "-p", "reviewer", "--cwd", str(tmp_path), "x")[0] == 0
    assert there["prompts"] and other["prompts"] == [] and not fake.did("pane", "run")


def test_cwd_is_refused_for_a_pinned_profile(fake, jk, root, tmp_path):
    pinned = tmp_path / "vault"
    pinned.mkdir()
    make_profile(root, "notes", f"skills: []\ncwd: {pinned}")
    idle = fake.add("notes")
    code, _, err = jk("send", "-p", "notes", "-C", str(tmp_path), "--title", "T", "x")
    assert code != 0
    assert f"notes is pinned to {pinned}: -C is not allowed for it; send without -C" in err
    assert idle["prompts"] == [] and not fake.did("pane", "run")
    assert not fake.did("agent", "prompt") and not fake.did("workspace", "rename")


def test_cwd_that_is_no_folder_starts_nothing(fake, jk, tmp_path):
    code, _, err = jk("send", "-p", "reviewer", "-C", str(tmp_path / "nope"), "x")
    assert code != 0 and "not a directory" in err and not fake.did("pane", "run")


@pytest.mark.parametrize("workspace", ["w0", "w7"])
def test_cwd_fails_while_the_single_instance_runs_anywhere(
    single, jk, monkeypatch, tmp_path, workspace
):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w0")
    there = single.add("router", pane=f"{workspace}:p9")
    code, _, err = jk("send", "-p", "router", "-C", str(tmp_path), "--title", "T", "x")
    assert code != 0
    assert f"{workspace}-p9-router in workspace {workspace}, pane {workspace}:p9" in err
    assert "allows only one instance" in err
    assert there["prompts"] == [] and not single.did("pane", "run")
    assert not single.did("agent", "prompt") and not single.did("workspace", "rename")


def test_cwd_starts_the_single_instance_when_none_runs(single, jk, monkeypatch, tmp_path):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w0")
    code, _, err = jk("send", "-p", "router", "-C", str(tmp_path), "x")
    assert code == 0, err
    assert single.find("w0-p1-router")["prompts"]


def test_new_workspace_starts_a_second_router_that_reports_nothing(single, jk, monkeypatch):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w0")
    caller = single.add("router", pane=SENDER)
    code, _, err = jk("send", "-p", "router", "--new-workspace", "--title", "Side quest", "x")
    assert code == 0, err
    (created,) = single.did("workspace", "create")
    assert "Side quest" in created and "--no-focus" in created
    assert not single.did("workspace", "rename") and caller["prompts"] == []
    (prompt,) = single.find("w1-p1-router")["prompts"]
    brief = Path(prompt.removeprefix("Read ").removesuffix(" and do the task in it."))
    assert brief.read_text() == "x"


def test_new_workspace_refuses_wait(fake, jk):
    code, _, err = jk("send", "-p", "script-writer", "--new-workspace", "--wait", "x")
    assert code == 1 and "--wait" in err and not fake.did("workspace", "create")


def test_new_workspace_takes_a_folder(fake, jk, monkeypatch, tmp_path):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w0")
    code, _, err = jk("send", "-p", "reviewer", "--new-workspace", "-C", str(tmp_path), "x")
    assert code == 0, err
    (created,) = fake.did("workspace", "create")
    assert created[created.index("--cwd") + 1] == str(tmp_path)
    (run,) = fake.did("pane", "run")
    assert shlex.split(run[-1])[-2:] == ["-C", str(tmp_path)]


def test_new_workspace_with_a_folder_never_adds_a_second_single(single, jk, tmp_path):
    single.add("router", pane="w7:p1")
    code, _, err = jk("send", "-p", "router", "--new-workspace", "-C", str(tmp_path), "x")
    assert code != 0 and "allows only one instance" in err
    assert not single.did("workspace", "create") and not single.did("pane", "run")


def test_wait_prints_the_reply_and_skips_the_footer(fake, jk):
    fake.add("script-writer")
    code, out, err = jk("send", "-p", "script-writer", "--wait", "x")
    [prompt] = fake.did("agent", "prompt")
    assert code == 0 and prompt[2] == "w0-p10-script-writer" and prompt[-1] == "--wait"
    assert out == "the reply\n" and brief_path(err).read_text() == "x"
    assert fake.calls[-1] == (
        "agent", "read", "w0-p10-script-writer", "--source", "recent", "--lines", "40"
    )  # fmt: skip


# ------------------------------------------------------------------ jk reply


@pytest.fixture
def worker(fake, monkeypatch):
    """The replying side: script-writer in w0:p20, the sender in SENDER."""
    sender = fake.add("router", pane=SENDER)
    fake.add("script-writer", pane="w0:p20")
    monkeypatch.setenv("HERDR_PANE_ID", "w0:p20")
    return sender


def test_reply_reaches_the_sender(worker, jk):
    code, _, err = jk("reply", "--to", SENDER, "wrote 40-knowledge/videos/x.md")
    path = brief_path(err)
    assert code == 0 and path.read_text() == "wrote 40-knowledge/videos/x.md"
    assert path.name.startswith("reply-w0-p20-script-writer-")
    assert worker["prompts"] == [f"Reply from w0-p20-script-writer: read {path}"]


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
    """The workspace script-writer: one script-writer in p1 (left), one in p2 (right)."""
    p1 = fake.workspace("script-writer")
    fake.call("pane", "split", p1, "--direction", "right", "--cwd", "/x", "--no-focus")
    first = fake.add("script-writer", status="working", pane=p1)
    fake.add("script-writer", status=second, pane="w1:p2")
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
    assert code == 0 and "closed w1-p2-script-writer (pane w1:p2)" in err
    assert fake.did("agent", "prompt") == [("agent", "prompt", "w1:p2", "/quit")]
    assert fake.did("pane", "close") == [("pane", "close", "w1:p2")]
    assert fake.find("w1-p1-script-writer") is first and first["prompts"] == []
    assert not fake.did("workspace", "close")


def test_close_by_name_leaves_the_other_panes(fake, jk):
    first = two_instances(fake)
    first["agent_status"] = "done"
    code, _, err = jk("close", "w1-p2-script-writer")
    assert code == 0 and "closed w1-p2-script-writer (pane w1:p2)" in err
    assert fake.did("pane", "close") == [("pane", "close", "w1:p2")]
    assert fake.find("w1-p1-script-writer") is first and first["prompts"] == []
    assert not fake.did("workspace", "close")


def test_close_by_name_closes_a_single_instance(single, jk):
    single.add("router", status="idle", pane="w1:p5")
    code, _, _ = jk("close", "w1-p5-router")
    assert code == 0 and single.did("pane", "close") == [("pane", "close", "w1:p5")]


@pytest.mark.parametrize(
    "target,why",
    [
        ("w1-p1-script-writer", "it is working"),
        ("w2-p5-script-writer", "it is in workspace w2"),
        ("w1-p9-random", "not an instance"),
        ("nobody", "no agent has that name"),
    ],
)
def test_close_by_name_says_why_it_will_not(fake, jk, target, why):
    two_instances(fake)
    fake.add("script-writer", status="idle", pane="w2:p5")
    fake.add("random", status="idle", pane="w1:p9")
    code, _, err = jk("close", target)
    assert code == 1 and why in err
    assert not fake.did("agent", "prompt") and not fake.did("pane", "close")


def test_close_closes_an_emptied_workspace(fake, jk):
    first = two_instances(fake)
    first["agent_status"] = "done"
    code, _, err = jk("close", "-p", "script-writer")
    assert code == 0 and "closed workspace script-writer (2 finished)" in err
    assert fake.did("workspace", "close") == [("workspace", "close", "w1")]
    assert not fake.did("pane", "close") and fake.workspaces == []


def test_close_everything_but_the_caller_and_strangers(fake, jk):
    fake.add("router", status="idle", pane=SENDER)  # the caller
    fake.add("random", status="idle")  # not an instance of any profile
    claude = fake.add("reviewer", "claude", status="done")
    code, _, _ = jk("close", "--workspace", "w0")
    assert code == 0 and fake.did("agent", "prompt") == [
        ("agent", "prompt", claude["pane_id"], "/exit")
    ]
    assert fake.find(SENDER) and fake.find("w0:p11") and fake.find(claude["pane_id"]) is None


def test_close_never_leaves_the_current_workspace(fake, jk):
    fake.add("script-writer", status="idle", pane="w1:p5")
    other = fake.add("script-writer", status="idle", pane="w2:p5")
    code, _, _ = jk("close", "-p", "script-writer")
    assert code == 0 and fake.find("w1:p5") is None and fake.find("w2:p5") is other
    assert other["prompts"] == []


def test_close_all_workspaces_is_explicit(fake, jk):
    fake.add("script-writer", status="idle", pane="w1:p5")
    fake.add("script-writer", status="idle", pane="w2:p5")
    code, _, _ = jk("close", "-p", "script-writer", "--all-workspaces")
    assert code == 0 and len(fake.did("pane", "close")) == 2


def test_close_without_a_workspace_refuses(fake, jk, monkeypatch):
    monkeypatch.delenv("HERDR_WORKSPACE_ID")
    fake.add("script-writer", status="idle")
    code, _, err = jk("close", "-p", "script-writer")
    assert code == 1 and "--all-workspaces" in err and not fake.did("agent", "prompt")


def test_close_with_nothing_finished(fake, jk):
    fake.add("script-writer", status="working")
    code, _, err = jk("close", "-p", "script-writer")
    assert code == 0 and "no finished instances" in err and not fake.did("pane", "close")


def test_an_agent_that_will_not_quit_is_closed_with_its_pane(fake, jk):
    fake.stubborn = True
    fake.add("script-writer", status="idle", pane="w1:p30")
    code, _, _ = jk("--config", "send.start_timeout=0", "close", "-p", "script-writer")
    assert code == 0 and fake.did("pane", "close") == [("pane", "close", "w1:p30")]


def test_close_outside_herdr(fake, jk, monkeypatch):
    fake.add("script-writer", status="idle")
    monkeypatch.delenv("HERDR_ENV")
    code, _, err = jk("close")
    assert code == 1 and "Herdr" in err and fake.calls == []


def test_title_renames_the_callers_workspace(fake, jk, monkeypatch):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w0")
    code, _, _ = jk("send", "-p", "script-writer", "--title", "  Q3   pricing\nreview ", "x")
    assert code == 0 and fake.did("workspace", "rename") == [
        ("workspace", "rename", "w0", "Q3 pricing review")
    ]


def test_a_second_title_does_not_rename_the_workspace(fake, jk, monkeypatch):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w0")
    jk("send", "-p", "script-writer", "--title", "First focus", "x")
    jk("send", "-p", "script-writer", "--title", "Second focus", "y")
    assert [c[3] for c in fake.did("workspace", "rename")] == ["First focus"]


def test_a_second_instance_tab_carries_its_number():
    from jk import herdr

    assert herdr.tab_label("Q3 pricing review", 1) == "Q3 pricing review"
    assert herdr.tab_label("Q3 pricing review", 2) == "Q3 pricing review 2"
    assert herdr.tab_label("Fix the bug\nmore detail", 1) == "Fix the bug"


# ------------------------------------------------------------------ single-instance profiles


@pytest.fixture
def single(fake, root):
    make_profile(root, "router", "skills: []\nsingle: true")
    return fake


def test_single_send_to_a_working_instance_delivers_to_it(single, jk):
    pane = single.workspace("router")
    busy = single.add("router", status="working", pane=pane)
    code, _, _ = jk("send", "-p", "router", "x")
    assert code == 0 and len(busy["prompts"]) == 1
    assert not single.did("tab", "create") and not single.did("workspace", "create")


def test_single_send_never_starts_a_second_when_all_are_busy(single, jk, monkeypatch):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")
    single.workspace("router")
    single.add("router", status="working", pane="w1:p1")
    jk("send", "-p", "router", "x")
    assert len(single.agents) == 1 and not single.did("pane", "run")


def test_single_send_to_a_blocked_instance_fails_and_types_nothing(single, jk):
    blocked = single.add("router", status="blocked")
    code, _, err = jk("send", "-p", "router", "x")
    assert code != 0 and "w0-p10-router is waiting for an answer" in err
    assert blocked["prompts"] == [] and not single.did("pane", "run")


def test_single_send_starts_one_when_none_exists(single, jk):
    code, _, _ = jk("send", "-p", "router", "x")
    assert code == 0 and len(single.did("pane", "run")) == 1
    assert len(single.find("w1-p1-router")["prompts"]) == 1


def test_single_send_ignores_another_workspaces_instance(single, jk, monkeypatch):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")
    single.add("router", status="working", pane="w2:p1")
    jk("send", "-p", "router", "x")
    assert single.find("w1-p1-router")["prompts"] and single.find("w2:p1")["prompts"] == []


def test_single_send_finds_a_registered_instance_by_name(single, jk):
    idle = single.add("router", status="idle")
    jk("send", "-p", "router", "x")
    assert len(idle["prompts"]) == 1


def test_close_without_a_profile_keeps_a_single_instance(single, jk, monkeypatch):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w0")
    router = single.add("router", status="idle", pane="w0:p30")
    other = single.add("script-writer", status="idle", pane="w0:p31")
    jk("close")
    assert "w0:p30" in single.agents and "w0:p31" not in single.agents and router and other


def test_close_with_the_profile_closes_a_single_instance(single, jk, monkeypatch):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w0")
    single.add("router", status="idle", pane="w0:p30")
    jk("close", "-p", "router")
    assert "w0:p30" not in single.agents


# -- registration of a hand-started session


def test_register_names_an_unnamed_pane(single):
    single.add(None, status="working", pane="w1:p1")
    cli._register("router", "pi", "w1:p1")
    assert single.find("w1:p1")["name"] == "w1-p1-router"


def test_register_names_by_pane_beside_another_workspaces_instance(single):
    single.add("router", pane="w2:p1")
    single.add(None, pane="w1:p1")
    cli._register("router", "pi", "w1:p1")
    assert single.find("w1:p1")["name"] == "w1-p1-router"


def test_register_never_renames_a_named_pane(single):
    single.add("mine", pane="w1:p1")
    cli._register("router", "pi", "w1:p1")
    assert single.find("w1:p1")["name"] == "w1-p1-mine"


def test_a_pane_started_by_send_does_not_register(single, jk):
    jk("send", "-p", "script-writer", "x")
    [run] = single.did("pane", "run")
    assert "JK_NO_REGISTER=1" in run[3]


# -- starting one by hand


def test_hand_start_names_the_pane_while_the_agent_runs(single, jk, monkeypatch):
    """launch() runs the agent as a child (never exec), so the naming thread outlives the start."""
    import time

    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")
    monkeypatch.setenv("HERDR_PANE_ID", "w1:p1")
    monkeypatch.delenv("JK_NO_REGISTER", raising=False)
    monkeypatch.setattr(cli, "_interactive", lambda: True)  # a human's pane has a terminal
    single.add(None, status="working", pane="w1:p1")
    named_during_run = []

    class Child:
        pid = 1

        def wait(self):
            deadline = time.monotonic() + 5
            while not single.find("w1:p1")["name"] and time.monotonic() < deadline:
                time.sleep(0.01)
            named_during_run.append(single.find("w1:p1")["name"])
            return 0

    monkeypatch.setattr(cli.subprocess, "Popen", lambda cmd, cwd=None, env=None: Child())
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"/bin/{name}")
    code, _, err = jk("-p", "router")
    assert code == 0, err
    assert named_during_run == ["w1-p1-router"]


def test_launch_never_replaces_the_process():
    import inspect

    assert "os.exec" not in inspect.getsource(cli)  # an exec would kill the naming thread


def test_hand_start_refused_when_the_workspace_has_one(single, monkeypatch):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")
    single.add("router", status="idle", pane="w1:p5")
    with pytest.raises(cli.JkError, match="w1:p5"):
        cli._refuse_second("router", "pi", None, False)
    cli._refuse_second("router", "pi", None, True)  # --force
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w2")
    cli._refuse_second("router", "pi", None, False)  # another workspace is fine


def test_jk_p_refuses_a_second_single_instance(single, jk, monkeypatch):
    monkeypatch.setenv("HERDR_WORKSPACE_ID", "w1")
    single.add("router", status="idle", pane="w1:p5")
    code, _, err = jk("-p", "router")
    assert code != 0 and "w1:p5" in err and "--force" in err
