"""Voice turns: adapters over a stub speech server + session shaping."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from circuitflow.models.base import CircuitFlowError
from circuitflow.voice import (OpenAICompatSynthesizer,
                               OpenAICompatTranscriber, VoiceSession,
                               voice_from_config)


class StubSpeech(BaseHTTPRequestHandler):
    seen = {}

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        type(self).seen = {"path": self.path,
                           "auth": self.headers.get("Authorization"),
                           "body": body}
        if self.path.endswith("/audio/transcriptions"):
            payload = json.dumps({"text": "checkout is down"}).encode()
            ctype = "application/json"
        else:
            payload = b"FAKE-MP3-AUDIO-BYTES"
            ctype = "audio/mpeg"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@pytest.fixture()
def speech_server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), StubSpeech)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d/v1" % httpd.server_address[1]
    httpd.shutdown()


def test_transcriber_multipart_and_auth(speech_server):
    stt = OpenAICompatTranscriber(base_url=speech_server, api_key="sk-v")
    assert stt.transcribe(b"RIFFfake", "audio/wav") == "checkout is down"
    assert StubSpeech.seen["path"].endswith("/audio/transcriptions")
    assert StubSpeech.seen["auth"] == "Bearer sk-v"
    assert b'name="file"' in StubSpeech.seen["body"]
    assert b"RIFFfake" in StubSpeech.seen["body"]


def test_synthesizer_streams_chunks(speech_server):
    tts = OpenAICompatSynthesizer(base_url=speech_server, api_key="sk-v")
    audio = b"".join(tts.synthesize("hello"))
    assert audio == b"FAKE-MP3-AUDIO-BYTES"
    payload = json.loads(StubSpeech.seen["body"])
    assert payload["model"] == "tts-1" and payload["input"] == "hello"


def test_voice_session_turn_and_stream(speech_server):
    session = VoiceSession(
        lambda text: "paged" if "down" in text else "ok",
        transcriber=OpenAICompatTranscriber(base_url=speech_server),
        synthesizer=OpenAICompatSynthesizer(base_url=speech_server))
    result = session.turn(b"RIFFfake")
    assert result == {"transcript": "checkout is down", "reply": "paged",
                      "audio": b"FAKE-MP3-AUDIO-BYTES"}
    frames = list(session.stream(b"RIFFfake"))
    assert [f["type"] for f in frames] == ["transcript", "reply", "audio"]
    assert len(session.history) == 4  # two turns remembered


def test_voice_from_config(monkeypatch):
    monkeypatch.setenv("VOICE_KEY", "sk-cfg")
    session = voice_from_config(
        {"voice": {"stt": {"model": "whisper-1", "key_env": "VOICE_KEY"},
                   "tts": {"voice": "onyx", "key_env": "VOICE_KEY"}}},
        lambda text: text)
    assert session.transcriber.api_key == "sk-cfg"
    assert session.synthesizer.voice == "onyx"


def test_transcriber_failure_is_named():
    stt = OpenAICompatTranscriber(base_url="http://127.0.0.1:9/v1")
    with pytest.raises(CircuitFlowError, match="transcription failed"):
        stt.transcribe(b"x")


def test_deepgram_adapters(speech_server):
    # Reuse the stub: it answers transcriptions with {"text": ...}; Deepgram's
    # shape differs, so stub its parser via a dedicated server below instead.
    from circuitflow.voice import DeepgramSynthesizer, DeepgramTranscriber

    assert DeepgramTranscriber(key_env="nope").api_key is None
    assert DeepgramSynthesizer().model == "aura-2-thalia-en"


def test_deepgram_wire_over_stub():
    import json as _json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            seen["path"] = self.path
            seen["auth"] = self.headers.get("Authorization")
            seen["body"] = self.rfile.read(length)
            if "/listen" in self.path:
                payload = _json.dumps({"results": {"channels": [{"alternatives": [
                    {"transcript": "deepgram heard this"}]}]}}).encode()
            else:
                payload = b"DG-AUDIO"
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % httpd.server_address[1]
    try:
        from circuitflow.voice import DeepgramSynthesizer, DeepgramTranscriber

        stt = DeepgramTranscriber(base_url=base, api_key="dg-key")
        assert stt.transcribe(b"audio-bytes") == "deepgram heard this"
        assert seen["auth"] == "Token dg-key"
        tts = DeepgramSynthesizer(base_url=base, api_key="dg-key")
        assert b"".join(tts.synthesize("say this")) == b"DG-AUDIO"
        assert _json.loads(seen["body"]) == {"text": "say this"}
    finally:
        httpd.shutdown()


def test_elevenlabs_wire_over_stub():
    import json as _json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            seen["path"] = self.path
            seen["key"] = self.headers.get("xi-api-key")
            seen["body"] = self.rfile.read(length)
            if "/speech-to-text" in self.path:
                payload = _json.dumps({"text": "eleven heard"}).encode()
            else:
                payload = b"EL-AUDIO"
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % httpd.server_address[1]
    try:
        from circuitflow.voice import ElevenLabsSynthesizer, ElevenLabsTranscriber

        stt = ElevenLabsTranscriber(base_url=base, api_key="el-key")
        assert stt.transcribe(b"audio-bytes") == "eleven heard"
        assert seen["key"] == "el-key"
        tts = ElevenLabsSynthesizer("voice-9", base_url=base, api_key="el-key")
        assert b"".join(tts.synthesize("say this")) == b"EL-AUDIO"
        assert "/text-to-speech/voice-9" in seen["path"]
    finally:
        httpd.shutdown()


def test_voice_session_as_flow_step_and_route(speech_server):
    from circuitflow.voice import voice_route

    session = VoiceSession(
        lambda text: "paged" if "down" in text else "ok",
        transcriber=OpenAICompatTranscriber(base_url=speech_server),
        synthesizer=OpenAICompatSynthesizer(base_url=speech_server))

    # As a step inside a flow body:
    def triage(input: dict) -> dict:
        result = session(input["audio"])
        return {"urgent": "down" in result["transcript"], "reply": result["reply"]}

    assert triage({"audio": b"RIFFfake"}) == {"urgent": True, "reply": "paged"}

    # As a serving route:
    import base64

    route = voice_route(session)
    out = route({"audio_b64": base64.b64encode(b"RIFFfake").decode()})
    assert out["transcript"] == "checkout is down"
    assert base64.b64decode(out["audio_b64"]) == b"FAKE-MP3-AUDIO-BYTES"

    with pytest.raises(CircuitFlowError, match="audio_b64"):
        route({})


def test_intent_step_and_flow_branching():
    from circuitflow import flow, models
    from circuitflow.voice import VoiceSession, make_intent_step

    replies = iter([
        '{"intent": "command", "topic": "restart", "answer": null}',
        '{"intent": "question", "topic": "hours", "answer": "9 to 5"}',
    ])
    models.configure({"models": {"fast": {"provider": "fake",
                                          "reply": lambda msgs: next(replies)}}})
    understand = make_intent_step("fast")

    class StubTranscriber:
        def __init__(self, text):
            self.text = text

        def transcribe(self, audio, mime="audio/wav"):
            return self.text

    class StubSynth:
        def synthesize(self, text):
            yield b"AUDIO"

    actions = []

    @flow
    def voice_turn(input: dict) -> dict:
        session = VoiceSession(lambda text: "spoken reply",
                               transcriber=input["stt"], synthesizer=StubSynth())
        turn = session(input["audio"])            # transcribe + default reply
        said = understand(turn["transcript"])     # classify the utterance
        if said["intent"] == "command":
            actions.append(("execute", said["topic"]))
            return {"action": "executed", "topic": said["topic"]}
        if said["intent"] == "question":
            actions.append(("answer", said["answer"]))
            return {"action": "speak", "text": said["answer"]}
        actions.append(("note", said["topic"]))
        return {"action": "logged"}

    try:
        cmd = voice_turn({"audio": b"x",
                          "stt": StubTranscriber("restart the worker please")})
        ask = voice_turn({"audio": b"x",
                          "stt": StubTranscriber("when are you open?")})
    finally:
        models.configure({})
    assert cmd == {"action": "executed", "topic": "restart"}
    assert ask == {"action": "speak", "text": "9 to 5"}
    assert actions == [("execute", "restart"), ("answer", "9 to 5")]


def test_voice_agent_calls_tools_and_speaks_result():
    from circuitflow import models
    from circuitflow.models.base import Reply, ToolCall
    from circuitflow.voice import VoiceAgent, voice_agent

    calls = []

    def lookup_order(orderId: str) -> dict:
        """Look up an order by ID."""
        calls.append(orderId)
        return {"orderId": orderId, "status": "shipped Tuesday"}

    replies = [
        Reply(text="", tool_calls=[ToolCall(id="c1", name="lookup_order",
                                            arguments={"orderId": "42"})]),
        Reply(text="Order 42 shipped Tuesday. Anything else?"),
    ]
    models.configure({"models": {"fast": {"provider": "fake", "replies": replies}}})
    try:
        agent = voice_agent("fast", tools=[lookup_order])
        assert isinstance(agent, VoiceAgent)
        assert agent("where is order 42?") == "Order 42 shipped Tuesday. Anything else?"
        assert calls == ["42"]

        spoken = []

        class CountingSynth:
            def synthesize(self, text):
                spoken.append(text)
                yield b"AUDIO:" + text.encode()

        class StubTranscriber:
            def transcribe(self, audio, mime="audio/wav"):
                return "where is order 42?"

        session = VoiceSession(agent, transcriber=StubTranscriber(),
                               synthesizer=CountingSynth())
        # Re-arm the fake replies for the streaming pass.
        models.configure({"models": {"fast": {"provider": "fake", "replies": [
            Reply(text="", tool_calls=[ToolCall(id="c1", name="lookup_order",
                                                arguments={"orderId": "42"})]),
            Reply(text="Order 42 shipped Tuesday. Anything else?"),
        ]}}})
        frames = list(session.stream(b"wav"))
        speak_frames = [f["text"] for f in frames if f["type"] == "speak"]
        assert speak_frames == ["Order 42 shipped Tuesday.", "Anything else?"]
        assert spoken == speak_frames  # TTS ran per sentence, not once at the end
        assert calls == ["42", "42"]
    finally:
        models.configure({})


def test_utterance_assembler_turn_taking():
    from circuitflow.voice import UtteranceAssembler

    a = UtteranceAssembler(pause_ms=700)
    assert a.feed("I want to restart", pause_after_ms=120) is None
    assert a.feed("the worker", pause_after_ms=900) == "I want to restart the worker"
    assert a.feed("hello there.", pause_after_ms=0) == "hello there."
    assert a.feed("some partial words", final=False) is None
    assert a.feed("some partial words", pause_after_ms=900) == "some partial words"
    assert a.feed("and then", pause_after_ms=100) is None
    assert a.flush() == "and then"


def test_session_feed_waits_for_complete_utterance():
    from circuitflow.voice import VoiceSession

    class StubTranscriber:
        def transcribe(self, audio, mime="audio/wav"):
            return "unused"

    class StubSynth:
        def synthesize(self, text):
            yield b"AUDIO"

    seen = []
    session = VoiceSession(lambda t: seen.append(t) or "ok",
                           transcriber=StubTranscriber(), synthesizer=StubSynth())
    assert session.feed(transcript="restart the", pause_after_ms=100) is None
    assert seen == []
    out = session.feed(transcript="worker please", pause_after_ms=900)
    assert out["transcript"] == "restart the worker please"
    assert seen == ["restart the worker please"]


def test_voice_agent_brief_context_and_web_ability():
    import circuitflow.websearch as websearch_mod
    from circuitflow import models
    from circuitflow.models.base import Reply, ToolCall
    from circuitflow.voice import voice_agent

    searched = []

    def fake_web_search(query, limit=6, config=None):
        searched.append(query)
        return {"results": [{"title": "Hours", "snippet": "9 to 5"}]}

    original = websearch_mod.web_search
    websearch_mod.web_search = fake_web_search
    seen_messages = []

    def reply(messages):
        seen_messages.extend(messages)
        if any(m.get("role") == "tool" for m in messages):
            return Reply(text="We are open 9 to 5.")
        return Reply(text="", tool_calls=[ToolCall(
            id="c1", name="_voice_web_search",
            arguments={"query": "opening hours"})])

    models.configure({"models": {"fast": {"provider": "fake", "reply": reply}}})
    try:
        agent = voice_agent("fast", brief="You are the shop assistant.",
                            context=lambda: "caller's ticket: refund",
                            abilities=["web"])
        assert agent("when are you open?") == "We are open 9 to 5."
    finally:
        websearch_mod.web_search = original
        models.configure({})
    assert searched == ["opening hours"]
    system_text = " ".join(str(m.get("content", "")) for m in seen_messages)
    assert "shop assistant" in system_text
    assert "caller's ticket: refund" in system_text


def test_voice_agent_flow_as_tool():
    from circuitflow import flow, models
    from circuitflow.models.base import Reply, ToolCall
    from circuitflow.voice import voice_agent

    executed = []

    @flow
    def restart_worker(input: dict) -> dict:
        """Restart a worker by name."""
        executed.append(input["name"])
        return {"restarted": input["name"]}

    def reply(messages):
        if any(m.get("role") == "tool" for m in messages):
            return Reply(text="Worker restarted.")
        return Reply(text="", tool_calls=[ToolCall(
            id="c1", name="restart_worker", arguments={"input": {"name": "w1"}})])

    models.configure({"models": {"fast": {"provider": "fake", "reply": reply}}})
    try:
        agent = voice_agent("fast", tools=[restart_worker])
        assert agent("restart worker w1") == "Worker restarted."
    finally:
        models.configure({})
    assert executed == ["w1"]


def test_session_nudges_once_on_long_pause_mid_utterance():
    from circuitflow.voice import VoiceSession

    class StubTranscriber:
        def transcribe(self, audio, mime="audio/wav"):
            return "unused"

    class StubSynth:
        def synthesize(self, text):
            yield b"AUDIO"

    seen = []
    session = VoiceSession(lambda t: seen.append(t) or "done",
                           transcriber=StubTranscriber(), synthesizer=StubSynth(),
                           nudge_ms=2500)
    assert session.feed(transcript="I want to restart", pause_after_ms=300) is None
    nudge = session.feed(transcript="", pause_after_ms=3000)
    assert nudge["type"] == "nudge"
    assert "go on" in nudge["reply"]
    assert seen == []  # the step never saw the fragment
    # Same pending utterance, still paused: not nudged twice.
    assert session.feed(transcript="", pause_after_ms=4000) is None
    done = session.feed(transcript="the worker", pause_after_ms=900)
    assert done["transcript"] == "I want to restart the worker"
    assert seen == ["I want to restart the worker"]


def test_voice_agent_default_prompt_refuses_half_finished():
    from circuitflow import models
    from circuitflow.voice import voice_agent

    seen = []

    def reply(messages):
        seen.extend(str(m.get("content", "")) for m in messages)
        return "go on"

    models.configure({"models": {"fast": {"provider": "fake", "reply": reply}}})
    try:
        agent = voice_agent("fast")
        assert agent("I was wondering if you could—") == "go on"
    finally:
        models.configure({})
    assert any("unfinished" in c for c in seen)


def test_voice_event_route_remote_events():
    from circuitflow.voice import VoiceSession, voice_event_route

    class StubSynth:
        def synthesize(self, text):
            yield b"AUDIO"

    session = VoiceSession(lambda t: "noted: " + t,
                           transcriber=None, synthesizer=StubSynth())
    route = voice_event_route(session)
    assert route({"type": "partial", "text": "restart the"}) == {"type": "pending"}
    assert route({"type": "final", "text": "restart the", "pause_after_ms": 100}) == {"type": "pending"}
    out = route({"type": "final", "text": "worker", "pause_after_ms": 900})
    assert out["type"] == "turn" or "transcript" in out
    assert out["transcript"] == "restart the worker"
    assert out["audio_b64"]


def test_local_backends_name_their_extra(monkeypatch):
    import sys as _sys

    from circuitflow.voice import LocalWhisperTranscriber, listen_local

    monkeypatch.setitem(_sys.modules, "faster_whisper", None)
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[voice-local\]"):
        LocalWhisperTranscriber()

    monkeypatch.setitem(_sys.modules, "sounddevice", None)
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[voice-local\]"):
        listen_local(object())


def test_voice_adapters_classify_http_errors():
    import io
    import urllib.error

    from circuitflow.models.base import AuthError
    from circuitflow.voice import _raise_classified

    err = urllib.error.HTTPError(
        "https://api.openai.com/v1/audio/speech", 401, "Unauthorized",
        {}, io.BytesIO(b'{"error": {"message": "bad key"}}'))
    with pytest.raises(AuthError, match="bad key"):
        _raise_classified(err, "https://api.openai.com/v1", "speech synthesis")


def test_session_greeting_and_route():
    from circuitflow.voice import VoiceSession, voice_event_route

    class StubSynth:
        def synthesize(self, text):
            yield b"A:" + text.encode()

    session = VoiceSession(lambda t: "ok", transcriber=None,
                           synthesizer=StubSynth(),
                           greeting="Hello, thanks for calling.")
    greeted = session.greet()
    assert greeted["type"] == "greeting"
    assert greeted["audio"] == b"A:Hello, thanks for calling."
    assert session.history == [{"role": "assistant",
                                 "content": "Hello, thanks for calling."}]

    route = voice_event_route(session)
    out = route({"type": "greet"})
    assert out["type"] == "greeting"
    assert out["audio_b64"]

    plain = VoiceSession(lambda t: "ok", transcriber=None, synthesizer=StubSynth())
    assert plain.greet() is None


def test_session_finish_flushes_pending_utterance():
    from circuitflow.voice import VoiceSession

    class StubSynth:
        def synthesize(self, text):
            yield b"AUDIO"

    seen = []
    session = VoiceSession(lambda t: seen.append(t) or "done",
                           transcriber=None, synthesizer=StubSynth())
    assert session.feed(transcript="restart the", pause_after_ms=100) is None
    out = session.finish()
    assert out["transcript"] == "restart the"
    assert seen == ["restart the"]
    assert session.finish() is None  # nothing left pending


def test_listen_local_diagnostics_and_live_turn(monkeypatch):
    import array as _array
    import sys as _sys
    import types as _types

    from circuitflow.voice import VoiceSession, listen_local

    def tone(amplitude, frames):
        return bytes(_array.array("h", [amplitude] * frames))

    script = (
        [tone(0, 1600)] * 3          # silence (noise floor settles)
        + [tone(9000, 1600)] * 8     # "speech"
        + [tone(0, 1600)] * 10       # pause -> flush at 700ms
        + [tone(0, 1600)] * 40       # trailing silence until max_seconds via reads exhausted
    )
    reads = iter(script)

    class FakeStream:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n):
            try:
                return next(reads), False
            except StopIteration:
                return tone(0, 1600), False

    fake_sd = _types.ModuleType("sounddevice")
    fake_sd.InputStream = lambda **kw: FakeStream()
    monkeypatch.setitem(_sys.modules, "sounddevice", fake_sd)

    seen_transcribed = []

    class StubTranscriber:
        def transcribe(self, audio, mime="audio/wav"):
            seen_transcribed.append(len(audio))
            return "restart the worker please"

    class StubSynth:
        def synthesize(self, text):
            yield b"AUDIO"

    session = VoiceSession(lambda t: "restarted", transcriber=StubTranscriber(),
                           synthesizer=StubSynth())
    events = []
    live = []
    turns = listen_local(session, max_seconds=0.1, on_turn=live.append,
                         on_event=events.append)
    assert seen_transcribed and seen_transcribed[0] > 0
    assert any(e["type"] == "speech_start" for e in events)
    assert any(e["type"] == "speech_end" for e in events)
    assert live and live[0]["transcript"] == "restart the worker please"
    assert turns == live


def test_listen_local_preroll_includes_audio_before_speech(monkeypatch):
    import array as _array
    import sys as _sys
    import types as _types

    from circuitflow.voice import VoiceSession, listen_local

    def tone(amplitude, frames):
        return bytes(_array.array("h", [amplitude] * frames))

    # 3 quiet frames (pre-roll), 4 loud, then silence to flush.
    script = ([tone(30, 1600)] * 3 + [tone(9000, 1600)] * 4
              + [tone(0, 1600)] * 12)
    reads = iter(script)

    class FakeStream:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n):
            try:
                return next(reads), False
            except StopIteration:
                return tone(0, 1600), False

    fake_sd = _types.ModuleType("sounddevice")
    fake_sd.InputStream = lambda **kw: FakeStream()
    monkeypatch.setitem(_sys.modules, "sounddevice", fake_sd)

    received = []

    class StubTranscriber:
        def transcribe(self, audio, mime="audio/wav"):
            received.append(audio)
            return "hello there"

    class StubSynth:
        def synthesize(self, text):
            yield b"AUDIO"

    session = VoiceSession(lambda t: "ok", transcriber=StubTranscriber(),
                           synthesizer=StubSynth())
    listen_local(session, max_seconds=0.1)
    # 4 speech frames = 12800 bytes; pre-roll adds up to 3 quiet frames (9600).
    assert received and len(received[0]) >= 12800 + 3200


def test_listen_local_gates_mic_during_playback(monkeypatch):
    import array as _array
    import sys as _sys
    import threading
    import time as _time
    import types as _types

    from circuitflow.voice import VoiceSession, listen_local

    def tone(amplitude, frames=1600):
        return bytes(_array.array("h", [amplitude] * frames))

    # burst1 (plays), burst2 DURING playback (must be gated), burst3 after.
    script = (
        [tone(9000)] * 4 + [tone(0)] * 10        # utterance 1 -> turn -> playback
        + [tone(9000)] * 4 + [tone(0)] * 10      # burst during playback: gated
        + [tone(9000)] * 4 + [tone(0)] * 30      # utterance 3 after playback
    )
    reads = iter(script)

    class FakeStream:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n):
            _time.sleep(0.01)  # let the playback thread run concurrently
            try:
                return next(reads), False
            except StopIteration:
                return tone(0), False

    fake_sd = _types.ModuleType("sounddevice")
    fake_sd.InputStream = lambda **kw: FakeStream()
    monkeypatch.setitem(_sys.modules, "sounddevice", fake_sd)

    transcribed = []

    class StubTranscriber:
        def transcribe(self, audio, mime="audio/wav"):
            transcribed.append(len(audio))
            return "hello"

    class StubSynth:
        def synthesize(self, text):
            yield b"AUDIO"

    session = VoiceSession(lambda t: "reply", transcriber=StubTranscriber(),
                           synthesizer=StubSynth())
    played = threading.Event()

    def on_turn(turn):
        played.set()
        _time.sleep(0.35)  # speakers busy ~35 frames worth

    turns = listen_local(session, max_seconds=0.5, on_turn=on_turn)
    assert played.is_set()
    # Burst 2 was gated: at most 2 transcriptions (burst1 + burst3).
    assert len(transcribed) <= 2


def test_voice_demo_script_compiles_and_parses_args():
    import py_compile
    import subprocess
    import sys

    src = "examples/voice_demo.py"
    py_compile.compile(src, doraise=True)
    out = subprocess.run([sys.executable, src, "--help"],
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0
    assert "--debug" in out.stdout and "--no-play" in out.stdout


def test_listen_local_on_turn_accepts_handler_list(monkeypatch):
    import array as _array
    import sys as _sys
    import types as _types

    from circuitflow.voice import VoiceSession, listen_local

    def tone(amplitude, frames=1600):
        return bytes(_array.array("h", [amplitude] * frames))

    script = [tone(9000)] * 4 + [tone(0)] * 12
    reads = iter(script)

    class FakeStream:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n):
            try:
                return next(reads), False
            except StopIteration:
                return tone(0), False

    fake_sd = _types.ModuleType("sounddevice")
    fake_sd.InputStream = lambda **kw: FakeStream()
    monkeypatch.setitem(_sys.modules, "sounddevice", fake_sd)

    class StubTranscriber:
        def transcribe(self, audio, mime="audio/wav"):
            return "hello there"

    class StubSynth:
        def synthesize(self, text):
            yield b"AUDIO"

    session = VoiceSession(lambda t: "hi", transcriber=StubTranscriber(),
                           synthesizer=StubSynth())
    calls = []
    listen_local(session, max_seconds=0.1,
                 on_turn=[lambda turn: calls.append("a"),
                          lambda turn: (_ for _ in ()).throw(RuntimeError("boom")),
                          lambda turn: calls.append("b")])
    import time as _time

    _time.sleep(0.3)  # handlers run on the playback thread
    assert calls == ["a", "b"]  # failing middle handler skipped, others ran


def test_voice_demo_graph_inventory():
    # The demo as the CLI sees it: voice_turn is the entry flow.
    from circuitflow.__main__ import _inventory, _load

    module = _load("examples/voice_demo.py")
    inv = _inventory(module)
    assert inv["flow"] == "voice_turn"
    kinds = {(n["name"], n["kind"]) for n in inv["nodes"]}
    assert ("voice_turn", "flow") in kinds
    assert ("restart_worker", "flow") in kinds
