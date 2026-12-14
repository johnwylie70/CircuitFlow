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
