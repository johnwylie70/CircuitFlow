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
    def phone_line(input: dict) -> dict:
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
        cmd = phone_line({"audio": b"x",
                          "stt": StubTranscriber("restart the worker please")})
        ask = phone_line({"audio": b"x",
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
