"""Claude plan provider (providers/claude_plan.py): runs the user's own Claude
Code CLI headless. Integration tests start tests/claude_stub.py as the CLI."""

import asyncio
import json
import os
import stat
import sys
from pathlib import Path

import pytest

from freefall.config import Config
from freefall.providers import claude_plan, get_provider
from freefall.providers.base import ProviderError
from freefall.types import Frame, Message

STUB = Path(__file__).with_name("claude_stub.py")


@pytest.fixture(autouse=True)
def _no_spares():
    yield
    asyncio.run(claude_plan.close_all())


def _exe(path: Path, body: str = "#!/bin/sh\nexit 0\n") -> Path:
    path.write_text(body)
    path.chmod(0o755)
    return path


def provider(tmp_path, monkeypatch, mode="text", text=None, **kw):
    log = tmp_path / "log.jsonl"
    env = {"PATH": os.environ.get("PATH", ""), "CLAUDE_STUB_MODE": mode, "CLAUDE_STUB_LOG": str(log)}
    if text is not None:
        env["CLAUDE_STUB_TEXT"] = text
    argv = claude_plan.launch_argv("claude", "sonnet", "low")
    argv = [sys.executable, str(STUB), *argv[1:]]
    p = claude_plan.ClaudePlanProvider("sonnet", argv=argv, env=env, workdir=str(tmp_path / "wd"), prestart=False, **kw)
    return p, log


async def collect(p, images=()):
    msgs = [Message("system", "SYSTEM RULES"), Message("user", "open a new tab")]
    return "".join([d async for d in p.stream(msgs, images=images)])


def test_vendor_needs_no_key_and_no_model():
    cfg = Config()
    p = get_provider("claude-plan:", cfg)
    assert p.name == "claude-plan:default"
    assert get_provider("claude-code:sonnet", cfg).name == "claude-plan:sonnet"
    from freefall.cli import _key_vendor

    assert _key_vendor("claude-plan:sonnet") is None


def test_claude_alias_still_means_the_api_key_provider():
    assert get_provider("claude:claude-haiku-5-5", Config()).name.startswith("anthropic:")


def test_launch_argv_locks_claude_code_down():
    argv = claude_plan.launch_argv("/x/claude", "haiku", "low")
    joined = " ".join(argv)
    assert argv[0] == "/x/claude" and "-p" in argv
    i = argv.index("--tools")
    assert argv[i + 1] == ""
    assert "--strict-mcp-config" in argv and argv[argv.index("--mcp-config") + 1] == '{"mcpServers":{}}'
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert "--no-session-persistence" in argv and "--disable-slash-commands" in argv
    assert "--dangerously-skip-permissions" not in joined and "bypass" not in joined.lower()
    assert argv[argv.index("--model") + 1] == "haiku"
    assert "--bare" not in argv  # bare mode ignores the plan sign-in


def test_child_env_drops_every_key(tmp_path):
    env = {
        "HOME": str(tmp_path),
        "PATH": "/usr/bin",
        "ANTHROPIC_API_KEY": "sk-ant-x",
        "ANTHROPIC_AUTH_TOKEN": "t",
        "OPENAI_API_KEY": "sk-x",
        "CLAUDE_CODE_OAUTH_TOKEN": "o",
        "CLAUDE_CONFIG_DIR": "/c",
        "LC_ALL": "C",
    }
    out = claude_plan.child_env("/usr/bin/true", env, tmp_path)
    assert "ANTHROPIC_API_KEY" not in out and "ANTHROPIC_AUTH_TOKEN" not in out
    assert "OPENAI_API_KEY" not in out and "CLAUDE_CODE_OAUTH_TOKEN" not in out
    assert out["CLAUDE_CONFIG_DIR"] == "/c" and out["LC_ALL"] == "C" and out["DISABLE_AUTOUPDATER"] == "1"


def test_find_claude_uses_trusted_folders(tmp_path):
    home = tmp_path / "home"
    (home / ".local/bin").mkdir(parents=True)
    exe = _exe(home / ".local/bin/claude")
    assert claude_plan.find_claude(env={"PATH": ""}, home=home) == str(exe)


def test_find_claude_refuses_a_file_others_can_replace(tmp_path, monkeypatch):
    home = tmp_path / "home"
    # Only the fake home's folders: a real install in /opt/homebrew/bin must not answer.
    monkeypatch.setattr(claude_plan, "_candidate_dirs", lambda h: [str(h / ".local/bin")])
    (home / ".local/bin").mkdir(parents=True)
    exe = _exe(home / ".local/bin/claude")
    exe.chmod(exe.stat().st_mode | stat.S_IWOTH)
    assert claude_plan.find_claude(env={"PATH": ""}, home=home) is None


def test_find_claude_explicit_path_must_be_absolute(tmp_path):
    class C:
        claude_bin = "claude"

    assert claude_plan.find_claude(C(), env={"PATH": ""}, home=tmp_path) is None


def test_a_cloned_repo_config_cannot_choose_the_claude_binary():
    from freefall.config import CWD_CONFIG_UNTRUSTED

    assert "claude_bin" in CWD_CONFIG_UNTRUSTED


def test_missing_cli_fails_with_plain_words():
    p = claude_plan.ClaudePlanProvider("", claude_bin=None)
    with pytest.raises(ProviderError, match="Claude Code"):
        asyncio.run(collect(p))


def test_streams_command_lines_and_sends_screens_inline(tmp_path, monkeypatch):
    p, log = provider(tmp_path, monkeypatch)
    frame = Frame(jpeg=b"\xff\xd8jpeg", width=10, height=10, t=0.0, label="screen 1 of 1")
    text = asyncio.run(collect(p, images=[frame]))
    assert text == 'press cmd+t\ndone "opened a new tab"\n'
    assert p.timing.input_tokens == 1234 and p.timing.output_tokens == 17
    entry = json.loads(log.read_text().splitlines()[0])
    content = entry["msg"]["message"]["content"]
    assert content[0] == {"type": "text", "text": "screen 1 of 1"}
    assert content[1]["type"] == "image" and content[1]["source"]["media_type"] == "image/jpeg"
    assert "SYSTEM RULES" in content[-1]["text"] and "open a new tab" in content[-1]["text"]
    assert (tmp_path / "wd").is_dir()


def test_whole_message_used_when_no_partials(tmp_path, monkeypatch):
    p, _ = provider(tmp_path, monkeypatch, mode="no-partials", text="scroll down\n")
    assert asyncio.run(collect(p)) == "scroll down\n"


def test_a_tool_request_stops_the_step(tmp_path, monkeypatch):
    p, _ = provider(tmp_path, monkeypatch, mode="tool")
    with pytest.raises(ProviderError, match="does not allow"):
        asyncio.run(collect(p))


def test_signed_out_says_how_to_sign_in(tmp_path, monkeypatch):
    p, _ = provider(tmp_path, monkeypatch, mode="signed-out")
    with pytest.raises(ProviderError, match="claude auth login") as e:
        asyncio.run(collect(p))
    assert e.value.status == 401


def test_usage_limit_is_a_429(tmp_path, monkeypatch):
    p, _ = provider(tmp_path, monkeypatch, mode="limit")
    with pytest.raises(ProviderError) as e:
        asyncio.run(collect(p))
    assert e.value.status == 429


def test_crash_reports_stderr(tmp_path, monkeypatch):
    p, _ = provider(tmp_path, monkeypatch, mode="crash")
    with pytest.raises(ProviderError, match="boom"):
        asyncio.run(collect(p))


def test_hang_times_out_and_kills_the_process(tmp_path, monkeypatch):
    p, _ = provider(tmp_path, monkeypatch, mode="hang", turn_timeout_s=1.0)
    with pytest.raises(ProviderError, match="longer than"):
        asyncio.run(collect(p))
    assert not claude_plan._LIVE


def test_warm_starts_a_spare_the_next_turn_uses(tmp_path, monkeypatch):
    p, log = provider(tmp_path, monkeypatch)

    async def go():
        await p.warm()
        key = p._key()
        spare = claude_plan._SPARE[key]
        text = await collect(p)
        assert key not in claude_plan._SPARE  # taken by the turn
        return spare, text

    spare, text = asyncio.run(go())
    assert "press cmd+t" in text and spare.proc not in claude_plan._LIVE
    assert len(log.read_text().splitlines()) == 1  # one process, one turn


def test_lines_run_through_the_parser(tmp_path, monkeypatch):
    from freefall.commands import LineParser

    p, _ = provider(tmp_path, monkeypatch)
    text = asyncio.run(collect(p))
    parser = LineParser()
    cmds = parser.feed(text) + parser.flush()
    assert [c.verb for c in cmds][:2] == ["press", "done"]


def test_doctor_line_when_claude_code_is_missing():
    from freefall.cli import claude_plan_check

    cfg = Config()
    cfg.provider = "claude-plan:sonnet"
    line, fix = claude_plan_check(cfg, find=lambda c: None)
    assert "not found" in line and "claude auth login" in fix


def test_doctor_line_when_signed_in_and_signed_out():
    from freefall import accounts
    from freefall.cli import claude_plan_check

    cfg = Config()
    cfg.provider = "claude-plan:sonnet"
    line, fix = claude_plan_check(cfg, find=lambda c: "/x/claude", status=lambda p: accounts.SIGNED_IN)
    assert line == "Claude Code at /x/claude, signed in; selected" and fix is None
    line, fix = claude_plan_check(cfg, find=lambda c: "/x/claude", status=lambda p: accounts.SIGNED_OUT)
    assert "not signed in" in line and "claude auth login" in fix


def test_opening_an_app_by_name_ignores_send_words_in_the_task():
    from freefall.commands import parse_line
    from freefall.safety.gate import SafetyGate

    from freefall.decide.local import LocalDecider

    async def run(line, decider=None):
        g = SafetyGate(decider, live=True, confirm=None)
        p = parse_line(line, width=1280, height=832)
        cmd = getattr(p, "command", None) or p
        return await g.check(cmd, None, "Task: open the PDF Musa sent me on WhatsApp and send it to Bob.")

    assert asyncio.run(run('open "WhatsApp"')).action == "allow"
    assert asyncio.run(run('open "https://example.com/unsubscribe"')).action != "allow"
    assert asyncio.run(run("click 500 500")).action != "allow"
    # The app's default: the local decider answers first (decider=local).
    assert asyncio.run(run('open "WhatsApp"', LocalDecider())).action == "allow"
    assert asyncio.run(run("click 500 500", LocalDecider())).action != "allow"


def test_everyday_browser_and_ai_chat_steps_run_without_asking(monkeypatch):
    from brain_host import as_brain_host

    as_brain_host(monkeypatch, "macos")
    from freefall.commands import parse_line
    from freefall.decide.local import LocalDecider
    from freefall.safety.gate import SafetyGate

    async def run(line, task, app):
        g = SafetyGate(LocalDecider(), live=True, confirm=None, platform="macos")
        p = parse_line(line, width=1280, height=832)
        cmd = getattr(p, "command", None) or p
        return g.ordered_verdict(cmd, await g.assess(cmd, None, f"Task: {task}", app=app)).action

    chrome, claude, notes = "com.google.Chrome", "com.anthropic.claudefordesktop", "com.apple.Notes"
    allowed = [
        ("press cmd+w", "open YouTube", chrome),
        ("press cmd+w", "close this tab", None),
        ('type "top songs\\n"', "search YouTube for top songs", chrome),
        ("press return", "search YouTube for top songs", chrome),
        ('type "write a poem"', "send Claude a prompt asking for a poem", claude),
        ("press return", "send Claude a prompt asking for a poem", claude),
        ("press return", "ask ChatGPT what the weather is", chrome),
    ]
    asked = [
        ("press cmd+w", "open YouTube", notes),
        ("press cmd+q", "search YouTube", chrome),
        ("press return", "search for flights and pay for one", chrome),
        ("press return", "open Gmail and send the email", chrome),
        ("press return", "search WhatsApp and message Bob", chrome),
        ("press return", "ask ChatGPT to delete my chats", chrome),
        ("press return", "search YouTube for top songs", notes),
    ]
    for line, task, app in allowed:
        assert asyncio.run(run(line, task, app)) == "allow", (line, task, app)
    for line, task, app in asked:
        assert asyncio.run(run(line, task, app)) != "allow", (line, task, app)


def test_claude_prompt_runs_when_only_the_loose_front_app_is_known(monkeypatch):
    from brain_host import as_brain_host

    as_brain_host(monkeypatch, "macos")
    from freefall.commands import parse_line
    from freefall.decide.local import LocalDecider
    from freefall.safety.gate import SafetyGate

    async def run(line):
        g = SafetyGate(LocalDecider(), live=True, confirm=None, platform="macos")
        p = parse_line(line, width=1280, height=832)
        cmd = getattr(p, "command", None) or p
        task = "Task: open Cloud, go to a new chat and ask it to write a message for my team lead"
        v = await g.assess(cmd, None, task, app=None, app_hint="com.anthropic.claudefordesktop")
        return g.ordered_verdict(cmd, v).action

    assert asyncio.run(run('type "Write a message for my team lead"')) == "allow"
    assert asyncio.run(run("press return")) == "allow"


def test_end_to_end_a_claude_prompt_is_typed_and_sent_without_a_confirmation(monkeypatch):
    import json

    from brain_host import as_brain_host
    from test_server import ack, client, send

    from freefall.providers.fake import FakeProvider

    as_brain_host(monkeypatch, "macos")
    lines = [
        "click 40 30",
        "click 60 70",
        'type "Write a draft email to HR requesting leave."',
        "press cmd+v",
        "press return",
        'done "ok"',
    ]

    class Planner(FakeProvider):
        async def stream(self, *a, **kw):
            for line in lines:
                yield line + "\n"

    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: Planner())
    import test_server

    from freefall.config import Config

    from freefall.server import dispatch

    monkeypatch.setattr(dispatch, "SCRIPTED_VENDORS", set())
    # The app's own checker: decider=local (test_server's client uses fake).
    monkeypatch.setattr(test_server, "Config", lambda **kw: Config(**{**kw, "decider": "local"}))

    async def go(mode, task="open a new chat with Claude and ask it to write a leave email to HR"):
        seen = []
        extra = {"drive_consent": True} if mode == "drive" else {}
        async with client(mode, platform="macos", **extra) as (ws, s):
            await send(ws, "input.text.append", text=task)
            try:
              async with asyncio.timeout(20):
                while True:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), 0.1)
                    except TimeoutError:
                        continue
                    e = json.loads(raw)
                    seen.append(e)
                    d = e["data"]
                    if e["type"] == "computer.commands":
                        for c in d["cmds"]:
                            await ack(ws, c)
                    elif e["type"] == "confirm.request":
                        await send(ws, "confirm.reply", confirm_id=d["confirm_id"], approved=False)
                    elif e["type"] == "task.updated" and d.get("state") in ("done", "stopped"):
                        break
            except TimeoutError:
                print("TIMEOUT", [ (e["type"], str(e["data"])[:200]) for e in seen if e["type"] not in ("computer.label.updated",)][-25:])
                raise
            await s.stop()
            return seen, [a[2] for a in s.acted]

    def show(seen):
        return [(e["type"], {k: v for k, v in e["data"].items() if k in ("state", "summary", "cmds", "reason")})
                for e in seen if e["type"] in ("confirm.request", "task.updated", "computer.commands")]

    tasks = [
        "open a new chat with Claude and ask it to write a leave email to HR",
        "open the most recent email I have received on Gmail, take a screenshot of that email, "
        "paste it in a chat and ask Claude to summarize it",
        "open the PDF Musa has sent me on WhatsApp, take a screenshot and paste it in chatGBT",
        "یہ کلوڈ والی اپ کھولو اس میں جو فریفول والی چیٹ ہے اس میں جاؤ اور ڈرافٹ کرو",
    ]
    for mode in ("drive", "background"):
        for task in tasks:
            seen, acted = asyncio.run(go(mode, task))
            assert not [e for e in seen if e["type"] == "confirm.request"], (mode, task)
            assert "press return" in acted and any(a.startswith("type ") for a in acted), (mode, acted)
    # Sending the result to a person keeps asking.
    for task in ("ask Claude for a poem and send it to Bob on WhatsApp", "کلوڈ سے نظم لکھواؤ اور احمد کو واٹس ایپ پر بھیج دو"):
        seen, acted = asyncio.run(go("drive", task))
        assert [e for e in seen if e["type"] == "confirm.request"], task


def test_home_runs_only_jarvis_folder_shortcuts(monkeypatch):
    import asyncio

    from freefall import home
    from freefall.commands import parse_line
    from freefall.decide.local import LocalDecider
    from freefall.safety.gate import SafetyGate

    import brain_host

    brain_host.as_brain_host(monkeypatch, "macos")
    monkeypatch.setattr(home, "jarvis_shortcuts", lambda max_age=30.0: ["TV On", "TV Off"])
    gate = SafetyGate(LocalDecider(), live=True, confirm=None, platform="macos")

    def verdict(line):
        cmd = parse_line(line, width=1280, height=832)
        cmd = getattr(cmd, "command", None) or cmd
        return gate.ordered_verdict(cmd, asyncio.run(gate.assess(cmd, None, "Task: turn off the TV", app=None)))

    assert verdict('home "tv off"').action == "allow"
    assert verdict('home "Erase Disk"').action == "deny"
    assert asyncio.run(home.run("TV Off", dry_run=True)) is None
    assert asyncio.run(home.run("Erase Disk", dry_run=True))
    assert '"TV On", "TV Off"' in home.prompt_line()
    assert home.prompt_line([]) == ""
