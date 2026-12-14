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


def _raise_classified(exc: Exception, url: str, what: str):
    """HTTP failures become the shared error vocabulary (401 -> AuthError,
    429 -> RateLimit, ...) exactly like transport.request_json."""
    import urllib.error as _urlerror

    from .models.transport import _classify

    if isinstance(exc, _urlerror.HTTPError):
        try:
            detail = exc.read().decode("utf-8", "replace")
        except Exception:
            detail = ""
        raise _classify(exc.code, detail, exc.reason, url, "", exc.headers) from exc
    raise CircuitFlowError("%s failed at %s: %s" % (what, url, exc)) from exc


class OpenAICompatTranscriber:
    """Speech-to-text over `POST /audio/transcriptions` (multipart)."""

    def __init__(self, model: str = "whisper-1", *,
                 base_url: str = "https://api.openai.com/v1",
                 api_key: Optional[str] = None, key_env: Optional[str] = None,
                 timeout: float = 120.0, language: Optional[str] = None) -> None:
        # No key is assumed: pass api_key= or name the env var with key_env=
        # (e.g. key_env="OPENAI_API_KEY"). Keyless local servers work as-is.
        # `language=` pins recognition ("en") instead of per-clip
        # auto-detection, which drifts when the mic hears the agent's
        # own playback in another accent/register.
        self.language = language
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = _key(api_key, key_env)
        self.timeout = timeout

    def transcribe(self, audio: bytes, mime: str = "audio/wav") -> str:
        suffix = Path("audio" + (".mp3" if "mpeg" in mime else ".wav")).suffix
        fields = {"model": self.model}
        if self.language:
            fields["language"] = self.language
        body, boundary = _multipart(fields, "file",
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
            _raise_classified(exc, self.base_url, "transcription")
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
            _raise_classified(exc, self.base_url, "speech synthesis")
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
            _raise_classified(exc, self.base_url, "deepgram transcription")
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
            _raise_classified(exc, self.base_url, "deepgram synthesis")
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
            _raise_classified(exc, self.base_url, "elevenlabs transcription")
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
            _raise_classified(exc, self.base_url, "elevenlabs synthesis")
        with response:
            while True:
                chunk = response.read(8192)
                if not chunk:
                    break
                yield chunk


class VoiceAgent:
    """An @agent built for voice: callable as a step, streamable by sentence.

    `voice_agent(..., tools=[...])` is the whole point of connecting
    voice to a workflow: the transcript goes to a real agent — with
    its tools and procs — and the *answer it computed by calling them*
    is what gets spoken:

        agent = voice_agent("fast", tools=[lookup_order], procs=[restart_worker])
        session = VoiceSession(agent, transcriber=…, synthesizer=…)
        session.turn(wav)        # speaks "Order 42 shipped Tuesday."
        session.stream(wav)      # …sentence by sentence, as computed

    `stream(text)` runs the agent in a thread and yields sentences as
    tokens accumulate (`@agent(on_token=…)`), so TTS starts on the
    first sentence instead of waiting for the full reply.
    """

    def __init__(self, agent_fn, queue, context=None):
        self._agent = agent_fn
        self._queue = queue
        self._context = context

    def _prepare(self, text: str) -> str:
        if not callable(self._context):
            return text
        extra = self._context()
        return "%s\n\nContext:\n%s" % (text, extra) if extra else text

    def _drain(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except Exception:
                return

    def __call__(self, text: str) -> str:
        try:
            result = self._agent(self._prepare(text))
            return result if isinstance(result, str) else str(result)
        finally:
            self._drain()  # on_token deltas from a synchronous call go nowhere

    def stream(self, text: str):
        import queue as _queue
        import re as _re
        import threading as _threading

        self._drain()
        errors = []

        text = self._prepare(text)

        def target():
            try:
                self._agent(text)
            except Exception as exc:  # surfaced after draining deltas
                errors.append(exc)
            finally:
                self._queue.put(None)

        thread = _threading.Thread(target=target, daemon=True)
        thread.start()
        buffer = ""
        sentence_end = _re.compile(r"(?<=[.!?])\s+")
        while True:
            delta = self._queue.get()
            if delta is None:
                break
            buffer += delta
            while True:
                match = sentence_end.search(buffer)
                if not match:
                    break
                sentence = buffer[:match.start() + 1].strip()
                buffer = buffer[match.end():]
                if sentence:
                    yield sentence
        thread.join()
        if errors:
            raise errors[0]
        if buffer.strip():
            yield buffer.strip()


def _voice_web_search(query: str, limit: int = 6) -> dict:
    """Search the web."""
    from .websearch import web_search

    return web_search(query, limit)


def _voice_web_read(url: str, max_chars: int = 12000) -> dict:
    """Read a web page as text."""
    from .websearch import web_read

    return web_read(url, max_chars)


def _ability_tools(abilities, project, sandbox) -> list:
    """Harness-style grants for a voice agent: web, files, shell."""
    from pathlib import Path as _Path

    tools: list = []
    for ability in abilities or ():
        if ability == "web":
            tools += [_voice_web_search, _voice_web_read]
        elif ability in ("files", "files-write", "shell"):
            from .harness.tools import Workspace, build_tools

            workspace = Workspace(_Path(project or "."))
            if ability == "shell":
                tools.append(build_tools(workspace, ["shell"], sandbox=sandbox)["shell"])
            else:
                built = build_tools(workspace, ["files"])
                wanted = ("read", "list", "search", "write") if ability == "files-write" \
                    else ("read", "list", "search")
                tools += [built[name] for name in wanted]
        else:
            raise CircuitFlowError(
                "unknown voice ability %r — known: web, files, files-write, shell"
                % (ability,))
    return tools


_DEFAULT_VOICE_PROMPT = (
    "Answer the caller briefly, in speech. Use your tools when they "
    "have the answer. Utterances may arrive unfinished: if what you "
    "receive is clearly mid-thought, do not answer it or act on it as "
    "if complete — reply with a short nudge to continue instead.")


def voice_agent(model: Any = "fast", *, prompt: str = _DEFAULT_VOICE_PROMPT,
                brief: Optional[str] = None, context=None, tools=None,
                abilities=None, project=None, sandbox=None, skills=None,
                input_guards=None, output_guards=None) -> VoiceAgent:
    """Build a VoiceAgent: `@agent(model=…, on_token=…)` with tools/skills.

    - `brief=` is the standing role (alias of `prompt=`, brief wins) —
      who the agent is, what it may do, how it should sound.
    - `context=` is a static string (baked into the system prompt) or
      a callable evaluated per utterance (appended to the material):
      account state, the caller's open ticket, today's date.
    - `abilities=[...]` grants harness-style tool groups: "web"
      (search/read), "files"/"files-write" (project read/list/search
      [+write] under `project=`), "shell" (under `sandbox=`).
    - `tools=` takes plain functions, `Tool` specs, `@proc` functions
      and whole `@flow` functions — a flow is just a callable, so
      flows-as-tools work unchanged. (Proc auto-discovery looks in
      the defining module's globals — here that is this file — so
      pass procs explicitly.)
    """
    import queue as _queue

    from .agent import agent as _agent

    deltas: "_queue.Queue" = _queue.Queue()
    system = brief or prompt
    dynamic_context = context if callable(context) else None
    if isinstance(context, str) and context:
        system = system + "\n\nContext:\n" + context
    all_tools = list(tools or []) + _ability_tools(abilities, project, sandbox)

    @_agent(model=model, tools=all_tools, skills=skills,
            procs=False, system=system, input_guards=input_guards,
            output_guards=output_guards, on_token=deltas.put)
    def _answer(text: str) -> str:
        """Answer."""

    return VoiceAgent(_answer, deltas, context=dynamic_context)

_CONTINUATION_WORDS = {
    "and", "or", "but", "so", "to", "the", "a", "an", "of", "in", "on",
    "for", "with", "my",
    "your", "want", "need", "is", "are", "was", "were",
}


class UtteranceAssembler:
    """Turn-taking at the text level: fragments in, whole utterances out.

    Speech does not arrive in sentences. A streaming transcriber emits
    partials (rewrites of the same words) and finals per segment, and
    a caller may pause mid-thought. The assembler joins fragments
    until an utterance is complete, where "complete" is: terminal
    punctuation, or a pause at least `pause_ms` long after a final
    segment whose last word is not a continuation word ("…restart the
    worker and —" is not done; "…restart the worker" with a long
    pause is). feed() returns the completed utterance or None.
    """

    def __init__(self, *, pause_ms: int = 700) -> None:
        self.pause_ms = int(pause_ms)
        self._pending = ""
        self._partial = ""

    @property
    def pending(self) -> str:
        return self._pending

    def _is_complete(self, text: str) -> bool:
        stripped = text.rstrip()
        if stripped.endswith((".", "?", "!", "…")):
            return True
        words = stripped.split()
        return bool(words) and words[-1].strip(",;:").lower() not in _CONTINUATION_WORDS

    def feed(self, text: str, *, final: bool = True,
             pause_after_ms: int = 0) -> Optional[str]:
        text = (text or "").strip()
        if not text:
            return None
        if not final:
            self._partial = text
            return None
        self._partial = ""
        candidate = (self._pending + " " + text).strip() if self._pending else text
        punctuated = candidate.rstrip().endswith((".", "?", "!", "…"))
        if punctuated or (pause_after_ms >= self.pause_ms and self._is_complete(candidate)):
            parts = candidate
            self._pending = ""
            return parts
        self._pending = candidate
        return None

    def flush(self) -> Optional[str]:
        """Force-emit whatever is pending (caller hung up, push-to-talk released)."""
        out = self._pending or self._partial
        self._pending = ""
        self._partial = ""
        return out or None


class VoiceSession:
    """One voice conversation shape: transcribe → step → synthesize."""

    def __init__(self, step: Callable[[Any], Any], *,
                 transcriber: Any, synthesizer: Any,
                 assembler: Optional[UtteranceAssembler] = None,
                 nudge_ms: int = 2500,
                 nudge_text: str = "Take your time — go on.",
                 greeting: Optional[str] = None) -> None:
        self.step = step
        self.transcriber = transcriber
        self.synthesizer = synthesizer
        self.assembler = assembler or UtteranceAssembler()
        self.nudge_ms = int(nudge_ms)
        self.nudge_text = nudge_text
        self.greeting = greeting
        self._nudged_for: Optional[str] = None
        self.history = []

    def feed(self, audio: Optional[bytes] = None, *,
             transcript: Optional[str] = None, mime: str = "audio/wav",
             final: bool = True, pause_after_ms: int = 0,
             synthesize: bool = True) -> Optional[Dict[str, Any]]:
        """One fragment in; a finished turn out, or None while the
        utterance is still incomplete (see UtteranceAssembler).

        Pass transcribed text directly (`transcript=`, for streaming
        STT partials/finals) or audio bytes to transcribe here.
        """
        text = transcript if transcript is not None else self.transcriber.transcribe(audio, mime)
        utterance = self.assembler.feed(text, final=final,
                                        pause_after_ms=pause_after_ms)
        if utterance is None:
            # Mid-thought and the pause is getting long: nudge once per
            # pending utterance ("take your time") instead of answering
            # a fragment — the step is never called with half a thought.
            pending = self.assembler.pending
            if (pending and pause_after_ms >= self.nudge_ms
                    and self._nudged_for != pending):
                self._nudged_for = pending
                spoken = (b"".join(self.synthesizer.synthesize(self.nudge_text))
                          if synthesize else None)
                return {"type": "nudge", "transcript": pending,
                        "reply": self.nudge_text, "audio": spoken}
            return None
        self._nudged_for = None
        return self._turn_text(utterance, synthesize=synthesize)

    def finish(self, *, synthesize: bool = True) -> Optional[Dict[str, Any]]:
        """End the session gracefully: force out any pending utterance.

        Call when the caller hangs up or the listening window ends —
        a half-finished thought the caller already spoke should still
        get its turn (through the step, nudges and all), not vanish.
        """
        pending = self.assembler.flush()
        if not pending:
            return None
        self._nudged_for = None
        return self._turn_text(pending, synthesize=synthesize)

    def _turn_text(self, transcript: str, *, synthesize: bool = True) -> Dict[str, Any]:
        reply = self.step(transcript)
        reply_text = reply if isinstance(reply, str) else str(reply)
        self.history.append({"role": "user", "content": transcript})
        self.history.append({"role": "assistant", "content": reply_text})
        spoken = b"".join(self.synthesizer.synthesize(reply_text)) if synthesize else None
        return {"transcript": transcript, "reply": reply_text, "audio": spoken}

    def __call__(self, audio: bytes, mime: str = "audio/wav") -> Dict[str, Any]:
        """The session as a workflow step: audio in, turn result out.

        Inside a @flow body this reads like the other node functions:

            result = voice_session(wav_bytes)
            if "down" in result["transcript"]:
                page_oncall(...)
        """
        return self.turn(audio, mime)

    def greet(self, *, synthesize: bool = True) -> Optional[Dict[str, Any]]:
        """The configured greeting as a spoken turn (None when unset).

        Call it when a caller connects; the text also lands in history
        as the assistant's first turn, so the agent knows it already
        said hello.
        """
        if not self.greeting:
            return None
        spoken = (b"".join(self.synthesizer.synthesize(self.greeting))
                  if synthesize else None)
        self.history.append({"role": "assistant", "content": self.greeting})
        return {"type": "greeting", "transcript": "", "reply": self.greeting,
                "audio": spoken}

    def turn(self, audio: bytes, mime: str = "audio/wav",
             synthesize: bool = True) -> Dict[str, Any]:
        """One full turn. Returns {transcript, reply, audio|None} and
        remembers the exchange in `history` as text turns."""
        transcript = self.transcriber.transcribe(audio, mime)
        return self._turn_text(transcript, synthesize=synthesize)

    def stream(self, audio: bytes, mime: str = "audio/wav") -> Iterator[Dict[str, Any]]:
        """The same turn as frames. With a streaming step (VoiceAgent):
        transcript, then per-sentence speak+audio frames as the reply
        is computed. Otherwise: transcript, reply, then audio chunks."""
        transcript = self.transcriber.transcribe(audio, mime)
        yield {"type": "transcript", "text": transcript}
        if hasattr(self.step, "stream"):
            sentences = []
            for sentence in self.step.stream(transcript):
                sentences.append(sentence)
                yield {"type": "speak", "text": sentence}
                for chunk in self.synthesizer.synthesize(sentence):
                    yield {"type": "audio", "chunk": chunk}
            reply_text = " ".join(sentences)
            self.history.append({"role": "user", "content": transcript})
            self.history.append({"role": "assistant", "content": reply_text})
            return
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
        if payload.get("type") == "greet":
            greeted = session.greet(synthesize=synthesize)
            if greeted is None:
                return {"type": "none"}
            return {**greeted,
                    "audio_b64": (_b64.b64encode(greeted["audio"]).decode("ascii")
                                  if greeted.get("audio") is not None else None),
                    "audio": None}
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


class LocalWhisperTranscriber:
    """Local speech-to-text with faster-whisper (no network, no API key).

    The transcriber for `listen_local`: model downloads once on first
    use. Needs `pip install circuitflow[voice-local]`.
    """

    def __init__(self, model: str = "base", *, device: str = "auto",
                 compute_type: str = "default") -> None:
        try:
            import faster_whisper
        except ImportError:
            raise CircuitFlowError(
                "local whisper needs faster-whisper — pip install "
                "circuitflow[voice-local]")
        self._model = faster_whisper.WhisperModel(
            model, device=device, compute_type=compute_type)

    def transcribe(self, audio: bytes, mime: str = "audio/wav") -> str:
        import tempfile
        from pathlib import Path as _Path

        suffix = ".mp3" if "mpeg" in mime else ".wav"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as fh:
            fh.write(audio)
            path = fh.name
        try:
            segments, _info = self._model.transcribe(path)
            return " ".join(seg.text for seg in segments).strip()
        finally:
            _Path(path).unlink(missing_ok=True)


def _rms_int16(data: bytes) -> float:
    """RMS level of little-endian int16 PCM (0.0 for empty/odd input)."""
    import array as _array
    import math as _math

    usable = len(data) - (len(data) % 2)
    if usable < 2:
        return 0.0
    samples = _array.array("h")
    samples.frombytes(data[:usable])
    if not samples:
        return 0.0
    return _math.sqrt(sum(int(x) * int(x) for x in samples) / len(samples))


def listen_local(session: VoiceSession, *, device: Optional[Any] = None,
                 samplerate: int = 16000, pause_ms: int = 700,
                 max_seconds: Optional[float] = None, on_turn=None,
                 on_event=None, gate_playback: bool = True) -> None:
    """Listen on the local microphone and drive the session (blocking).

    Energy-based endpointing: audio records until `pause_ms` of
    quiet, then the clip becomes one utterance through the session's
    assembler (so mid-thought pauses still hold, nudges included).
    Returns every completed turn dict; Ctrl-C or `max_seconds` stops
    (a pending half-finished utterance is flushed into a final turn,
    never dropped). `on_turn` fires the moment each turn — reply or
    nudge — completes: pass one callable or a list of handler
    callables, each optional — playback, logging, analytics, saving
    clips — and they run on a playback thread so the mic keeps
    listening while handlers work. While a reply is playing the mic
    is gated off (`gate_playback`, default on): without it the mic
    transcribes the agent's own speakers and the loop talks to itself
    — half-duplex is the safe default for speaker+mic on one device;
    disable it with headphones.
    Playing replies back is the caller's speakers — iterate the
    returned turns' `audio`, or run `listen_local` on a thread and
    drain `session.history`. Needs
    `pip install circuitflow[voice-local]` (sounddevice).
    """
    try:
        import sounddevice as _sd
    except ImportError:
        raise CircuitFlowError(
            "local microphone listening needs sounddevice — pip install "
            "circuitflow[voice-local]")
    import io as _io
    import time as _time
    import wave as _wave

    turns = []
    _playing = {"count": 0}
    started = _time.time()
    frame_ms = 100
    frames_per = int(samplerate * frame_ms / 1000)
    silent_frames = 0
    recording = bytearray()
    heard = False
    noise_floor = 40.0  # adaptive: quiet room tone tracked while silent
    last_diag = 0.0
    # Pre-roll: the last ~300ms of quiet audio, prepended when speech
    # starts — without it the first consonants ("restart" -> "start")
    # are clipped by the detector's reaction time.
    from collections import deque as _deque

    preroll = _deque(maxlen=3)

    def _diag(event: Dict[str, Any]) -> None:
        if on_event is not None:
            on_event(event)

    _diag({"type": "listening", "samplerate": samplerate, "pause_ms": pause_ms})

    def _run_handlers(res) -> None:
        """Every on_turn handler, each isolated: one failing handler
        must not kill the others (or the loop)."""
        handlers = on_turn if isinstance(on_turn, (list, tuple)) else [on_turn]
        for handler in handlers:
            try:
                handler(res)
            except Exception as exc:
                _log.warning("voice on_turn handler failed: %s", exc)

    def _flush() -> None:
        nonlocal recording, silent_frames, heard
        if not heard or not recording:
            recording = bytearray()
            silent_frames = 0
            heard = False
            return
        buf = _io.BytesIO()
        with _wave.open(buf, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(samplerate)
            wav.writeframes(bytes(recording))
        _diag({"type": "speech_end", "clip_ms": len(recording) * 1000 // (samplerate * 2)})
        result = session.feed(buf.getvalue(), pause_after_ms=pause_ms + frame_ms)
        if result is not None:
            turns.append(result)
            _diag({"type": result.get("type", "turn"),
                   "transcript": result.get("transcript", ""),
                   "reply": result.get("reply", "")})
            if on_turn is not None:
                # Handlers on their own thread, counted so the read
                # loop can gate the mic while speakers are playing.
                import threading as _threading

                def _play(res=result):
                    _playing["count"] += 1
                    try:
                        _run_handlers(res)
                    finally:
                        _playing["count"] -= 1

                _threading.Thread(target=_play, daemon=True).start()
        elif session.assembler.pending:
            _diag({"type": "pending", "text": session.assembler.pending})
        recording = bytearray()
        silent_frames = 0
        heard = False

    try:
        with _sd.InputStream(samplerate=samplerate, channels=1,
                             dtype="int16", device=device,
                             blocksize=frames_per) as stream:
            while max_seconds is None or _time.time() - started < max_seconds:
                data, _overflowed = stream.read(frames_per)
                raw = data.tobytes() if hasattr(data, "tobytes") else bytes(data)
                if gate_playback and _playing["count"] > 0:
                    preroll.clear()
                    continue  # speakers are playing: discard, don't transcribe ourselves
                level = _rms_int16(raw)
                threshold = max(120.0, noise_floor * 4.0)
                if level > threshold:
                    if not heard:
                        _diag({"type": "speech_start", "rms": round(level)})
                        recording += b"".join(preroll)
                    heard = True
                    silent_frames = 0
                    recording += raw
                elif heard:
                    recording += raw
                    silent_frames += frame_ms
                    if silent_frames >= pause_ms:
                        _flush()
                else:
                    preroll.append(raw)
                    # Track the floor slowly downward-compatible: creep
                    # up is capped so quiet speech keeps registering.
                    if level > 0:
                        noise_floor = min(noise_floor * 0.98 + level * 0.02,
                                          noise_floor + 2.0)
                    if _time.time() - last_diag > 3:
                        last_diag = _time.time()
                        _diag({"type": "level", "rms": round(level),
                               "threshold": round(threshold)})
    except KeyboardInterrupt:
        pass
    _flush()
    _diag({"type": "finished", "turns": len(turns)})
    finished = session.finish()
    if finished is not None:
        turns.append(finished)
        if on_turn is not None:
            _run_handlers(finished)  # synchronous at shutdown: nothing is lost
    return turns


def voice_event_route(session: VoiceSession, *, synthesize: bool = True):
    """A serve-ready callable for REMOTE callers: events in, turns out.

    When the user is in a browser/on another machine you never see
    their microphone — you receive events. This route is the receiving
    end, shaped for any serve dialect:

        POST {"type": "partial", "text": "I want to restart…"}
          -> {"type": "pending"}
        POST {"type": "final", "text": "the worker", "pause_after_ms": 900}
          -> {"type": "nudge"|"turn", "transcript": …, "reply": …, "audio_b64": …}
        POST {"audio_b64": …, "mime": "audio/wav"}   # raw clip instead
          -> same turn dict, transcribed server-side

    The browser side is ten lines with the Web Speech API (see docs).
    """
    import base64 as _b64

    def route(payload: Any) -> Dict[str, Any]:
        payload = payload if isinstance(payload, dict) else {}
        kind = payload.get("type")
        if kind == "greet":
            greeted = session.greet(synthesize=synthesize)
            if greeted is None:
                return {"type": "none"}
            return {**greeted,
                    "audio_b64": (_b64.b64encode(greeted["audio"]).decode("ascii")
                                  if greeted.get("audio") is not None else None),
                    "audio": None}
        if kind in ("partial", "final", "transcript") or "text" in payload:
            result = session.feed(
                transcript=str(payload.get("text") or ""),
                final=kind != "partial",
                pause_after_ms=int(payload.get("pause_after_ms") or 0),
                synthesize=synthesize)
            if result is None:
                return {"type": "pending"}
            result.setdefault("type", "turn")
            return {**result,
                    "audio_b64": (_b64.b64encode(result["audio"]).decode("ascii")
                                  if result.get("audio") is not None else None),
                    "audio": None}
        if payload.get("audio_b64") or payload.get("audio"):
            encoded = payload.get("audio_b64") or payload.get("audio")
            result = session.turn(_b64.b64decode(str(encoded)),
                                  str(payload.get("mime") or "audio/wav"),
                                  synthesize=synthesize)
            result.setdefault("type", "turn")
            return {**result,
                    "audio_b64": (_b64.b64encode(result["audio"]).decode("ascii")
                                  if result.get("audio") is not None else None),
                    "audio": None}
        raise CircuitFlowError(
            "voice event route needs {type: partial|final, text} or {audio_b64}")

    return route


def voice_websocket(session: VoiceSession, *, synthesize: bool = True):
    """A FastAPI websocket handler for remote voice events (live feel).

    Register it on your app: `app.websocket("/voice")(voice_websocket(session))`.
    Each client message is an event-route payload; each reply is one
    JSON message (`pending` while the utterance builds).
    """
    import asyncio as _asyncio
    import base64 as _b64

    route = voice_event_route(session, synthesize=synthesize)

    async def handler(websocket: Any) -> None:
        await websocket.accept()
        try:
            while True:
                message = await websocket.receive_json()
                reply = await _asyncio.to_thread(route, message)
                await websocket.send_json(reply)
        except Exception:
            return

    return handler


__all__ = ["OpenAICompatTranscriber", "OpenAICompatSynthesizer",
           "DeepgramTranscriber", "DeepgramSynthesizer",
           "ElevenLabsTranscriber", "ElevenLabsSynthesizer",
           "VoiceSession", "voice_from_config", "voice_route",
           "make_intent_step", "VoiceAgent", "voice_agent",
           "UtteranceAssembler", "LocalWhisperTranscriber", "listen_local",
           "voice_event_route", "voice_websocket"]
