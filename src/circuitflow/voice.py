"""Voice turns — speech in, your step, speech out (`pip install circuitflow`, stdlib only).

The turn-based voice shape every provider's API decomposes into:

    audio bytes ──transcribe──▶ text ──your @agent/@flow step──▶ reply text
                                                  │
    audio bytes ◀──synthesize── reply text ◀──────┘

    session = VoiceSession(step=answer, transcriber=…, synthesizer=…)
    result = session.turn(wav_bytes)       # {"transcript", "reply", "audio"}
    for chunk in session.stream(wav_bytes):  # transcript → reply → audio chunks

Adapters speak the OpenAI audio API (`/audio/transcriptions`,
`/audio/speech`) — OpenAI itself plus every compatible gateway — over
urllib, transcriptions as multipart, speech as streamed bytes. Bring
any provider that speaks that shape with `base_url=`/`api_key=` (from
the environment, never the file in spirit: pass `key_env=`), or your
own objects with `transcribe(audio: bytes, mime: str) -> str` /
`synthesize(text: str) -> Iterator[bytes]`.

Honest boundary: this is turn-based voice (push-to-talk, voice notes,
call recordings), not a duplex realtime websocket agent. If a
provider's realtime API is the point, wrap it as a tool in a flow —
the lib does not pretend a websocket transport is a transcription
call.
"""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, Optional

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("voice")


def _key(api_key: Optional[str], key_env: Optional[str]) -> Optional[str]:
    if api_key:
        return api_key
    return os.environ.get(key_env) if key_env else None


def _multipart(fields: Dict[str, str], file_field: str, filename: str,
               data: bytes, mime: str) -> bytes:
    boundary = "circuitflowvoice7ma4bdic"
    chunks = []
    for name, value in fields.items():
        chunks.append(
            ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
             % (boundary, name, value)).encode("utf-8"))
    chunks.append(
        ("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n"
         "Content-Type: %s\r\n\r\n" % (boundary, file_field, filename, mime)
         ).encode("utf-8") + data + b"\r\n")
    chunks.append(("--%s--\r\n" % boundary).encode("utf-8"))
    return b"".join(chunks), boundary


class OpenAICompatTranscriber:
    """Speech-to-text over `POST /audio/transcriptions` (multipart)."""

    def __init__(self, model: str = "whisper-1", *,
                 base_url: str = "https://api.openai.com/v1",
                 api_key: Optional[str] = None, key_env: Optional[str] = None,
                 timeout: float = 120.0) -> None:
        # No key is assumed: pass api_key= or name the env var with key_env=
        # (e.g. key_env="OPENAI_API_KEY"). Keyless local servers work as-is.
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = _key(api_key, key_env)
        self.timeout = timeout

    def transcribe(self, audio: bytes, mime: str = "audio/wav") -> str:
        suffix = Path("audio" + (".mp3" if "mpeg" in mime else ".wav")).suffix
        body, boundary = _multipart({"model": self.model}, "file",
                                     "audio" + suffix, audio, mime)
        headers = {"Content-Type": "multipart/form-data; boundary=" + boundary}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        request = urllib.request.Request(
            self.base_url + "/audio/transcriptions", data=body,
            headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8", "replace"))
        except Exception as exc:
            raise CircuitFlowError(
                "transcription failed at %s: %s" % (self.base_url, exc)) from exc
        text = data.get("text")
        if not isinstance(text, str):
            raise CircuitFlowError(
                "transcription response from %s carried no text" % self.base_url)
        return text


class OpenAICompatSynthesizer:
    """Text-to-speech over `POST /audio/speech`, streamed back in chunks."""

    def __init__(self, model: str = "tts-1", voice: str = "alloy", *,
                 base_url: str = "https://api.openai.com/v1",
                 api_key: Optional[str] = None, key_env: Optional[str] = None,
                 response_format: str = "mp3", timeout: float = 120.0) -> None:
        # As the transcriber: no key assumed — api_key= or key_env= names it.
        self.model = model
        self.voice = voice
        self.base_url = base_url.rstrip("/")
        self.api_key = _key(api_key, key_env)
        self.response_format = response_format
        self.timeout = timeout

    def synthesize(self, text: str) -> Iterator[bytes]:
        payload = json.dumps({
            "model": self.model, "voice": self.voice, "input": text,
            "response_format": self.response_format,
        }).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        request = urllib.request.Request(
            self.base_url + "/audio/speech", data=payload, headers=headers,
            method="POST")
        try:
            response = urllib.request.urlopen(request, timeout=self.timeout)
        except Exception as exc:
            raise CircuitFlowError(
                "speech synthesis failed at %s: %s" % (self.base_url, exc)) from exc
        with response:
            while True:
                chunk = response.read(8192)
                if not chunk:
                    break
                yield chunk


# ── named-provider adapters (same protocols, other services) ──────────────

class DeepgramTranscriber:
    """Speech-to-text via Deepgram's prerecorded API.

    `POST /v1/listen?model=…` with the audio bytes as the body and
    `Authorization: Token <key>` — no key assumed, pass `api_key=` or
    `key_env="DEEPGRAM_API_KEY"`.
    """

    def __init__(self, model: str = "nova-2", *,
                 base_url: str = "https://api.deepgram.com",
                 api_key: Optional[str] = None, key_env: Optional[str] = None,
                 timeout: float = 120.0) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = _key(api_key, key_env)
        self.timeout = timeout

    def transcribe(self, audio: bytes, mime: str = "audio/wav") -> str:
        url = "%s/v1/listen?model=%s" % (self.base_url, self.model)
        headers = {"Content-Type": mime}
        if self.api_key:
            headers["Authorization"] = "Token " + self.api_key
        request = urllib.request.Request(url, data=audio, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8", "replace"))
        except Exception as exc:
            raise CircuitFlowError(
                "deepgram transcription failed at %s: %s" % (self.base_url, exc)) from exc
        try:
            return data["results"]["channels"][0]["alternatives"][0]["transcript"]
        except (KeyError, IndexError, TypeError):
            raise CircuitFlowError(
                "deepgram response from %s carried no transcript" % self.base_url)


class DeepgramSynthesizer:
    """Text-to-speech via Deepgram Aura (`POST /v1/speak`)."""

    def __init__(self, model: str = "aura-2-thalia-en", *,
                 base_url: str = "https://api.deepgram.com",
                 api_key: Optional[str] = None, key_env: Optional[str] = None,
                 timeout: float = 120.0) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = _key(api_key, key_env)
        self.timeout = timeout

    def synthesize(self, text: str) -> Iterator[bytes]:
        url = "%s/v1/speak?model=%s" % (self.base_url, self.model)
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Token " + self.api_key
        request = urllib.request.Request(
            url, data=json.dumps({"text": text}).encode("utf-8"),
            headers=headers, method="POST")
        try:
            response = urllib.request.urlopen(request, timeout=self.timeout)
        except Exception as exc:
            raise CircuitFlowError(
                "deepgram synthesis failed at %s: %s" % (self.base_url, exc)) from exc
        with response:
            while True:
                chunk = response.read(8192)
                if not chunk:
                    break
                yield chunk


class ElevenLabsTranscriber:
    """Speech-to-text via ElevenLabs Scribe (`POST /v1/speech-to-text`)."""

    def __init__(self, model: str = "scribe_v1", *,
                 base_url: str = "https://api.elevenlabs.io",
                 api_key: Optional[str] = None, key_env: Optional[str] = None,
                 timeout: float = 120.0) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = _key(api_key, key_env)
        self.timeout = timeout

    def transcribe(self, audio: bytes, mime: str = "audio/wav") -> str:
        suffix = ".mp3" if "mpeg" in mime else ".wav"
        body, boundary = _multipart({"model_id": self.model}, "file",
                                     "audio" + suffix, audio, mime)
        headers = {"Content-Type": "multipart/form-data; boundary=" + boundary}
        if self.api_key:
            headers["xi-api-key"] = self.api_key
        request = urllib.request.Request(
            self.base_url + "/v1/speech-to-text", data=body,
            headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8", "replace"))
        except Exception as exc:
            raise CircuitFlowError(
                "elevenlabs transcription failed at %s: %s" % (self.base_url, exc)) from exc
        text = data.get("text")
        if not isinstance(text, str):
            raise CircuitFlowError(
                "elevenlabs response from %s carried no text" % self.base_url)
        return text


class ElevenLabsSynthesizer:
    """Text-to-speech via ElevenLabs (`POST /v1/text-to-speech/{voice_id}`)."""

    def __init__(self, voice_id: str, *, model: str = "eleven_multilingual_v2",
                 base_url: str = "https://api.elevenlabs.io",
                 api_key: Optional[str] = None, key_env: Optional[str] = None,
                 timeout: float = 120.0) -> None:
        self.voice_id = voice_id
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = _key(api_key, key_env)
        self.timeout = timeout

    def synthesize(self, text: str) -> Iterator[bytes]:
        url = "%s/v1/text-to-speech/%s" % (self.base_url, self.voice_id)
        headers = {"Content-Type": "application/json", "Accept": "audio/mpeg"}
        if self.api_key:
            headers["xi-api-key"] = self.api_key
        request = urllib.request.Request(
            url, data=json.dumps({"text": text, "model_id": self.model}).encode("utf-8"),
            headers=headers, method="POST")
        try:
            response = urllib.request.urlopen(request, timeout=self.timeout)
        except Exception as exc:
            raise CircuitFlowError(
                "elevenlabs synthesis failed at %s: %s" % (self.base_url, exc)) from exc
        with response:
            while True:
                chunk = response.read(8192)
                if not chunk:
                    break
                yield chunk


class VoiceSession:
    """One voice conversation shape: transcribe → step → synthesize."""

    def __init__(self, step: Callable[[Any], Any], *,
                 transcriber: Any, synthesizer: Any) -> None:
        self.step = step
        self.transcriber = transcriber
        self.synthesizer = synthesizer
        self.history = []

    def __call__(self, audio: bytes, mime: str = "audio/wav") -> Dict[str, Any]:
        """The session as a workflow step: audio in, turn result out.

        Inside a @flow body this reads like the other node functions:

            result = voice_session(wav_bytes)
            if "down" in result["transcript"]:
                page_oncall(...)
        """
        return self.turn(audio, mime)

    def turn(self, audio: bytes, mime: str = "audio/wav",
             synthesize: bool = True) -> Dict[str, Any]:
        """One full turn. Returns {transcript, reply, audio|None} and
        remembers the exchange in `history` as text turns."""
        transcript = self.transcriber.transcribe(audio, mime)
        reply = self.step(transcript)
        reply_text = reply if isinstance(reply, str) else str(reply)
        self.history.append({"role": "user", "content": transcript})
        self.history.append({"role": "assistant", "content": reply_text})
        spoken = b"".join(self.synthesizer.synthesize(reply_text)) if synthesize else None
        return {"transcript": transcript, "reply": reply_text, "audio": spoken}

    def stream(self, audio: bytes, mime: str = "audio/wav") -> Iterator[Dict[str, Any]]:
        """The same turn as frames: transcript, then audio chunks as they
        arrive from the synthesizer, closing with the full reply."""
        transcript = self.transcriber.transcribe(audio, mime)
        yield {"type": "transcript", "text": transcript}
        reply = self.step(transcript)
        reply_text = reply if isinstance(reply, str) else str(reply)
        self.history.append({"role": "user", "content": transcript})
        self.history.append({"role": "assistant", "content": reply_text})
        yield {"type": "reply", "text": reply_text}
        for chunk in self.synthesizer.synthesize(reply_text):
            yield {"type": "audio", "chunk": chunk}


def voice_route(session: VoiceSession, *, synthesize: bool = True) -> Callable[[Any], Any]:
    """A serve-ready flow callable for a voice session.

    Payload in (JSON):  {"audio_b64": …, "mime": "audio/wav"}
    Result out (JSON):  {"transcript": …, "reply": …, "audio_b64": …|None}

    Drop it into any serve dialect or bundle like any other flow:

        app = build_app({"/voice": voice_route(session)})

    so the workflow host and the voice providers stay independent
    deployment choices, exactly like sandbox endpoints.
    """
    import base64 as _b64

    def route(payload: Any) -> Dict[str, Any]:
        payload = payload if isinstance(payload, dict) else {}
        encoded = payload.get("audio_b64") or payload.get("audio")
        if not encoded:
            raise CircuitFlowError(
                "voice route needs payload['audio_b64'] (base64 audio)")
        audio = _b64.b64decode(str(encoded))
        result = session.turn(audio, str(payload.get("mime") or "audio/wav"),
                              synthesize=synthesize)
        return {
            "transcript": result["transcript"],
            "reply": result["reply"],
            "audio_b64": (_b64.b64encode(result["audio"]).decode("ascii")
                          if result["audio"] is not None else None),
        }

    return route


def make_intent_step(model: Any = "fast"):
    """A step that reads a transcript and returns structured intent.

    The voice layer deliberately does not decide what an utterance
    *is* — that is a model judgement, like any other classification in
    a flow. This builds the step for it: an `@agent` whose reply is
    forced through JSON to ``{"intent", "topic", "answer"}`` where
    intent is one of "question" | "statement" | "command". The flow
    then branches actions on the label (answer it, log/page it, or —
    for commands — confirm before executing):

        understand = make_intent_step("fast")

        @flow
        def phone_line(input):
            turn = voice_session(input["audio"])
            said = understand(turn["transcript"])
            if said["intent"] == "command":
                ...  # act, ideally behind ui.confirm()/a park
            elif said["intent"] == "question":
                ...
            return {"intent": said["intent"], ...}

    Utterance boundaries come from the audio itself: one clip / one
    push-to-talk segment / one provider-final segment is one
    utterance — wrap a streaming provider's finals as your
    transcriber's return value and each final arrives here as a turn.
    """
    from .agent import agent as _agent

    @_agent(model=model)
    def _understand(text: str) -> dict:
        """Classify this utterance. Reply with JSON only:
        {"intent": "question" | "statement" | "command",
         "topic": "<short topic>", "answer": "<draft answer for a question, else null>"}
        A question asks for information. A command asks the system to
        do something. A statement informs or reports."""

    return _understand


def voice_from_config(config: Dict[str, Any], step: Callable[[Any], Any]) -> VoiceSession:
    """A VoiceSession from CONFIG["voice"] = {"stt": {...}, "tts": {...}}.

    Each side takes OpenAICompat* kwargs verbatim (model, base_url,
    key_env, …) — the env var supplies the key, as everywhere else.
    """
    voice_cfg = (config or {}).get("voice") or {}
    stt = OpenAICompatTranscriber(**dict(voice_cfg.get("stt") or {}))
    tts = OpenAICompatSynthesizer(**dict(voice_cfg.get("tts") or {}))
    return VoiceSession(step, transcriber=stt, synthesizer=tts)


__all__ = ["OpenAICompatTranscriber", "OpenAICompatSynthesizer",
           "DeepgramTranscriber", "DeepgramSynthesizer",
           "ElevenLabsTranscriber", "ElevenLabsSynthesizer",
           "VoiceSession", "voice_from_config", "voice_route",
           "make_intent_step"]
