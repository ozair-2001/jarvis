"""Acting while the user is still talking (Session.cut_phrase, take_words) and
taking what they say during a task (Brain.steer). Real WebSocket frames, a
scripted planner and speech-to-text, no OS input."""

import asyncio
import json

import pytest

from freefall.audio.utterance import is_no, is_noise_phrase, is_yes, phrase_ready
from freefall.providers.fake import FakeProvider
from freefall.server.dispatch import hard_to_undo
from freefall.commands import parse_line
from brain_host import as_brain_host
from test_early_stt import quiet, voiced
from test_server import HEADER, ack, client, frame, send


class Phrases:
    """Speech-to-text that gives the next scripted phrase per recording piece."""

    name = "fake:phrases"

    def __init__(self, *texts):
        self.texts, self.calls = list(texts), 0

    async def transcribe(self, pcm, rate):
        self.calls += 1
        await asyncio.sleep(0.01)
        return self.texts.pop(0)


class Planner(FakeProvider):
    """One script per model call; records the prompt of each. A script is a
    list of chunks, where None hangs until the call is cancelled."""

    def __init__(self, *scripts):
        super().__init__()
        self.scripts, self.prompts, self.dropped = list(scripts), [], 0

    async def stream(self, messages, **kw):
        self.prompts.append(messages[-1].content)
        try:
            for chunk in self.scripts.pop(0):
                if chunk is None:
                    await asyncio.Event().wait()
                yield chunk
        except (asyncio.CancelledError, GeneratorExit):
            self.dropped += 1
            raise


class Mic:
    def __init__(self, ws):
        self.ws, self.seq = ws, 0

    async def say(self, *chunks):
        for chunk in chunks:
            for i in range(0, len(chunk), 960):
                self.seq += 1
                await self.ws.send(HEADER.pack(2, 0, self.seq) + chunk[i : i + 960])


async def event(ws, *kinds, timeout=3, **fields):
    async with asyncio.timeout(timeout):
        while True:
            e = json.loads(await ws.recv())
            if e["type"] == "error" and "error" not in kinds:
                raise AssertionError(e["data"])
            if e["type"] in kinds and fields.items() <= e["data"].items():
                return e["data"]


async def line(ws):
    return (await event(ws, "computer.commands"))["cmds"][0]


@pytest.fixture
def setup(monkeypatch):
    def go(stt, planner):
        monkeypatch.setattr("freefall.server.session.make_stt", lambda *a, **kw: stt)
        monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    return go


def run(body, mode="dry-run", **create):
    async def go():
        async with client(mode, **create) as (ws, s):
            s.cfg.stt_early = "on"
            await body(ws, s, Mic(ws))

    asyncio.run(go())


PHRASE = (voiced(500), quiet(900))


def test_the_first_phrase_starts_while_the_talk_keys_are_held(setup):
    planner = Planner(["click 4 6\n", None], ['done "ok"\n'])
    setup(Phrases("find my next meeting", "and show next week"), planner)

    async def body(ws, s, mic):
        await mic.say(*PHRASE)
        await event(ws, "task.updated", title="find my next meeting")
        c = await line(ws)  # acting, and the keys are still held
        assert c["line"] == "click 4 6"
        await ack(ws, c)
        await mic.say(voiced(400))
        await send(ws, "input.audio.end")
        await ack(ws, await line(ws))
        await event(ws, "task.updated", state="done")
        assert len(s.tasks.list()) == 1  # one task, not two

    run(body)
    assert len(planner.prompts) == 2 and planner.dropped == 1
    assert "and show next week" in planner.prompts[1] and "click 4 6 (ok" in planner.prompts[1]


def test_a_correction_drops_the_lines_not_yet_run(setup):
    planner = Planner(["click 4 6\n", "click 8 9\n", "click 20 20\n", None], ["click 30 30\n", 'done "ok"\n'])
    setup(Phrases("click the red button", "no the blue button"), planner)

    async def body(ws, s, mic):
        await mic.say(*PHRASE)
        first = await line(ws)
        await mic.say(*PHRASE)
        async with asyncio.timeout(3):
            while not s.planning.unheard:
                await asyncio.sleep(0.01)
        await ack(ws, first)  # already sent: it finishes and is acknowledged
        c = await line(ws)
        assert c["line"] == "click 30 30"
        await ack(ws, c)
        await ack(ws, await line(ws))
        await event(ws, "task.updated", state="done")

    run(body)
    assert "no the blue button" in planner.prompts[1]
    assert "click 4 6 (ok" in planner.prompts[1]


def test_talking_during_a_task_from_an_earlier_recording_steers_it(setup):
    planner = Planner([None], ['done "ok"\n'])
    setup(Phrases("find a flight to Lahore", "make it business class"), planner)

    async def body(ws, s, mic):
        await mic.say(voiced(400))
        await send(ws, "input.audio.end")
        await event(ws, "computer.label.updated", label="Thinking")
        async with asyncio.timeout(3):
            while not planner.prompts:
                await asyncio.sleep(0.01)
        await mic.say(voiced(400))
        await send(ws, "input.audio.end")
        await ack(ws, await line(ws))
        await event(ws, "task.updated", state="done")
        assert [t.title for t in s.tasks.list()] == ["find a flight to Lahore"]

    run(body)
    assert "make it business class" in planner.prompts[1]


def test_saying_stop_mid_task_stops_while_the_keys_are_held(setup):
    setup(Phrases("find my next meeting", "stop"), Planner([None]))

    async def body(ws, s, mic):
        await mic.say(*PHRASE)
        await event(ws, "computer.label.updated", label="Thinking")
        await mic.say(*PHRASE)
        await event(ws, "computer.label.updated", label="Paused")
        assert not s.turn_busy() and not s.phrases and not s.mid_request()

    run(body)


def test_an_unfinished_phrase_waits_for_the_rest(setup):
    planner = Planner(['done "ok"\n'])
    setup(Phrases("search for the", "weather in Karachi"), planner)

    async def body(ws, s, mic):
        await mic.say(*PHRASE)
        await asyncio.sleep(0.15)
        assert s.job is None and s.fragment == "search for the"
        await mic.say(*PHRASE)
        await event(ws, "task.updated", title="search for the weather in Karachi")

    run(body)


def test_a_step_that_commits_waits_until_they_finish_talking(setup, monkeypatch):
    as_brain_host(monkeypatch, "macos")
    planner = Planner(["click 4 6\n", "press return\n", None], ['done "ok"\n'])
    setup(Phrases("search the web for shoes", "no search for boots"), planner)

    async def body(ws, s, mic):
        await mic.say(*PHRASE)
        c = await line(ws)
        await mic.say(voiced(300))  # talking again before Return is due
        await asyncio.sleep(0.05)
        assert s.mid_request()
        await ack(ws, c)
        await asyncio.sleep(0.2)
        assert s.sent_cmd_id == c["cmd_id"]  # Return did not go out
        await mic.say(quiet(900))
        nxt = await line(ws)
        assert nxt["line"].startswith("done")  # and never does: they changed their mind

    run(body)
    assert "press return (skipped" in planner.prompts[1]


def test_speaking_withdraws_an_open_confirmation_and_yes_does_not_approve_it(setup, monkeypatch):
    as_brain_host(monkeypatch, "macos")
    monkeypatch.setattr("freefall.server.dispatch.SCRIPTED_VENDORS", set())  # let it leave dry-run
    planner = Planner(["press cmd+delete\n", None], ['done "ok"\n'])
    setup(Phrases("tidy up my downloads", "yes", "leave the files alone"), planner)

    async def body(ws, s, mic):
        await mic.say(*PHRASE)
        q = await event(ws, "confirm.request")
        await mic.say(*PHRASE)
        await asyncio.sleep(0.15)
        assert s.asking == q["confirm_id"]  # a spoken yes never approves a delete
        await mic.say(*PHRASE)
        c = await line(ws)
        assert c["line"].startswith("done")
        await ack(ws, c)
        assert not s.stopped

    run(body, mode="background")


def test_words_said_as_a_task_ends_become_the_next_task(setup):
    planner = Planner(['done "opened"\n'], ['done "ok"\n'])
    setup(Phrases("find my next meeting"), planner)

    async def body(ws, s, mic):
        await mic.say(*PHRASE)
        c = await line(ws)
        verify = s.planning._verify_done

        async def late(summary):
            s.planning.steer("now check the mail for it")
            return await verify(summary)

        s.planning._verify_done = late
        await ack(ws, c)
        await event(ws, "task.updated", title="now check the mail for it")
        async with asyncio.timeout(3):
            while len(planner.prompts) < 2:
                await asyncio.sleep(0.01)

    run(body)
    assert "find my next meeting" in planner.prompts[1]


def test_turned_off_nothing_starts_before_release(setup):
    setup(Phrases("find my next meeting"), Planner(['done "ok"\n']))

    async def body(ws, s, mic):
        s.cfg.act_while_speaking = False
        await mic.say(*PHRASE)
        await asyncio.sleep(0.15)
        assert s.job is None and not s.phrases
        await send(ws, "input.audio.end")
        await event(ws, "task.updated", title="find my next meeting")

    run(body)


def test_an_open_microphone_in_a_quiet_room_never_overflows(setup):
    stt = Phrases()
    setup(stt, Planner())

    async def body(ws, s, mic):
        for i in range(130):
            await ws.send(HEADER.pack(2, 0, i + 1) + quiet(1000))
        await ws.send(frame(18))
        async with asyncio.timeout(5):
            while s.ring.newest().seq != 18:
                await asyncio.sleep(0.01)
        assert not s.audio_overflow and len(s.audio) <= 48000 * 11

    run(body)
    assert stt.calls == 0


@pytest.mark.parametrize(
    "text, ready",
    [
        ("open Safari please", True),
        ("search for the", False),
        ("Open", False),
        ("open Safari and", False),
        ("I want to...", False),
        ("کیلنڈر کھول دو", True),
        ("کیلنڈر کھولو اور", False),
        ("打开日历应用", True),
        ("", False),
    ],
)
def test_phrase_ready(text, ready):
    assert phrase_ready(text) is ready


def test_bare_answers_and_noise():
    assert is_yes("Yes.") and not is_yes("yes open it") and is_no("No!") and not is_no("no the blue one")
    assert is_noise_phrase("Thank you.") and not is_noise_phrase("thank you note to Sam")


@pytest.mark.parametrize(
    "text, waits",
    [
        ("press return", True),
        ("press cmd+w", True),
        ("press delete", True),
        ('type "a\\nb"', True),
        ('home "TV on"', True),
        ("press cmd+t", False),
        ('type "hello"', False),
        ("click 4 6", False),
        ('open "Safari"', False),
    ],
)
def test_hard_to_undo(text, waits):
    assert hard_to_undo(parse_line(text, width=100, height=100)) is waits
