# Voice

Adding voice to an agent you already have is one session object:

```python
from circuitflow import models
from circuitflow.voice import (
    OpenAICompatSynthesizer, OpenAICompatTranscriber, VoiceSession, voice_agent,
)

models.configure({"models": {"fast": {"provider": "openai", "model": "gpt-4o-mini",
                                      "key": "OPENAI_API_KEY"}}})
agent = voice_agent("fast", brief="You are the shop assistant.")
session = VoiceSession(
    agent,
    transcriber=OpenAICompatTranscriber(key_env="OPENAI_API_KEY"),
    synthesizer=OpenAICompatSynthesizer(key_env="OPENAI_API_KEY"),
    greeting="Hello, thanks for visiting the shop.",
)
reply_turn = session.turn(wav_bytes)   # {"transcript", "reply", "audio"}
```

That's it — speech to text, your step answers, text back to speech,
with history kept for you (`session.history` accumulates text turns
across calls). Tools, briefs, turn-taking and providers are below;
none of them change this shape.

The full runnable version — greeting through the speakers, live
microphone, tool calls, spoken confirmations — is in the repository
demos folder:

```bash
pip install circuitflow[voice-local]   # microphone capture
export OPENAI_API_KEY=sk-...
python examples/voice_demo.py --debug  # diagnostics on; drop --debug to hide them
```

Try: *"where is order forty two?"* then *"restart worker w1"* — the
agent calls the functions and confirms out loud.

## Intercepting turns: `on_turn` handlers

`on_turn` is where a voice session meets the rest of your system.
Every completed turn — reply or nudge — is handed to your handlers
as a dict (`{type, transcript, reply, audio}`), so you can intercept
exactly what was heard and said:

```python
def intercept(turn):
    print("caller said:", turn["transcript"])
    print("agent said:  ", turn["reply"])
    save_call_log(turn)          # your persistence, your format

turns = listen_local(session, on_turn=[intercept, play_reply, log_turn])
```

Pass one handler or a list — each is optional, each runs isolated
(a failing handler logs a warning and never kills the others or the
loop), and during listening they run on a thread so playback never
blocks the mic (which is also what gates it, above):

- **play** the reply (above),
- **log** every exchange (`calls.jsonl`, above),
- **persist** clips/transcripts, emit metrics, post to your queue —
  a turn dict is `{type, transcript, reply, audio}`, so handlers are
  just functions over it.

Handlers *observe and react*; they don't change the outcome. To
decide outcomes, intercept earlier where blocking is the point:

| Seam | When | Can block? |
|---|---|---|
| `input_guards=` | material before the model | yes — `GuardBlocked` |
| `on_token=` | each streamed token | no — observe/react live |
| `on_turn` handlers | turn complete (reply or nudge) | no — play/log/persist |
| `output_guards=` | coerced result before return | yes — `GuardBlocked` |
| runner `on_event` | each node boundary in a flow | no — observe |

## A complete program

A complete program — tools, a flow as a tool, greeting, handlers and the live mic loop, runnable as-is:

```python
import json, shutil, subprocess
from pathlib import Path

from circuitflow import flow, models, proc
from circuitflow.voice import (
    OpenAICompatSynthesizer, OpenAICompatTranscriber, VoiceSession,
    listen_local, voice_agent,
)

CONFIG = {"models": {"fast": {"provider": "openai", "model": "gpt-4o-mini",
                              "key": "OPENAI_API_KEY"}}}
models.configure(CONFIG)


@proc(description="Look up an order by its ID. Use when the user mentions an order number.")
def lookup_order(orderId: str) -> dict:
    """Look up an order by ID."""
    return {"orderId": orderId, "status": "shipped Tuesday"}


@flow
def restart_worker(input: dict) -> dict:
    """Restart a named worker."""
    return {"restarted": input.get("name")}


def play_reply(turn):                      # handler 1: hear the reply
    if turn.get("audio") and shutil.which("afplay"):
        Path("/tmp/reply.mp3").write_bytes(turn["audio"])
        subprocess.run(["afplay", "/tmp/reply.mp3"], check=False)


def log_turn(turn):                        # handler 2: keep the call log
    with open("calls.jsonl", "a") as fh:
        fh.write(json.dumps({k: turn.get(k) for k in ("type", "transcript", "reply")}) + "\n")


agent = voice_agent("fast", tools=[restart_worker],
                    brief="You are the shop assistant.")
session = VoiceSession(
    agent,
    transcriber=OpenAICompatTranscriber(key_env="OPENAI_API_KEY", language="en"),
    synthesizer=OpenAICompatSynthesizer(key_env="OPENAI_API_KEY"),
    greeting="Hello, thanks for visiting the shop. How can I help?",
)
play_reply(session.greet())
turns = listen_local(session, on_turn=[play_reply, log_turn])  # Ctrl-C ends gracefully
```

`lookup_order` needs no `tools=` entry: it is a `@proc`, and the lib
hands every `@proc` in the module to the agent automatically (the
description says *when* to call it). `restart_worker` is listed
explicitly because it is a whole `@flow` used as a tool.

Run it with `pip install circuitflow[voice-local]` and a key in the
environment; the repository demo (`examples/voice_demo.py`) is this
program with `--debug`/`--no-play` switches.

## Streaming a turn

```python
for frame in session.stream(wav_bytes):
    if frame["type"] == "audio":
        send_to_speaker(frame["chunk"])        # chunks as they arrive
```

Frames arrive in order: `transcript`, `reply`, then `audio` chunks.
Useful for push-to-talk and voice-note flows where the caller should
hear the answer start as soon as speech finishes generating.

## Your provider, your endpoint

Both adapters speak the OpenAI-compatible audio API
(`/audio/transcriptions`, `/audio/speech`). No key is assumed — name
the env var explicitly with `key_env=` (or pass `api_key=`), and point
`base_url=` at OpenAI itself or any compatible gateway. A keyless
local server needs neither. Keys never live in the file:

```python
from circuitflow.voice import voice_from_config

CONFIG = {"voice": {
    "stt": {"model": "whisper-1", "key_env": "VOICE_KEY"},
    "tts": {"model": "tts-1", "voice": "onyx",
            "base_url": "https://voice.internal/v1", "key_env": "VOICE_KEY"},
}}

session = voice_from_config(CONFIG, answer_step)
```

Own stack instead? Anything with `transcribe(audio, mime) -> str`
and `synthesize(text) -> Iterator[bytes]` plugs into `VoiceSession`
unchanged — a local whisper process, a cloud speech service, a test
double.

## Other providers: shipped adapters and custom ones

Only the `OpenAICompat*` pair speaks the OpenAI-compatible wire
(OpenAI itself plus any compatible gateway). Deepgram and ElevenLabs
below are **native** provider APIs shipped as adapters — same
two-method protocols, their own endpoints and auth (keys named
explicitly, none assumed):

```python
from circuitflow.voice import DeepgramTranscriber, DeepgramSynthesizer, ElevenLabsTranscriber, ElevenLabsSynthesizer

stt = DeepgramTranscriber(key_env="DEEPGRAM_API_KEY")
tts = ElevenLabsSynthesizer("voice_123", key_env="ELEVENLABS_API_KEY")
session = VoiceSession(answer, transcriber=stt, synthesizer=tts)
```

Everything else is a small custom class — the protocol is two
methods. Google Cloud Speech-to-Text + Text-to-Speech, for example:

```python
import base64, os, urllib.request, json

class GoogleTranscriber:
    def transcribe(self, audio: bytes, mime: str = "audio/wav") -> str:
        body = json.dumps({
            "config": {"encoding": "LINEAR16", "sampleRateHertz": 16000,
                       "languageCode": "en-US"},
            "audio": {"content": base64.b64encode(audio).decode()},
        }).encode()
        req = urllib.request.Request(
            "https://speech.googleapis.com/v1p1beta1/speech:recognize",
            data=body, method="POST",
            headers={"Content-Type": "application/json",
                     "x-goog-api-key": os.environ["GOOGLE_API_KEY"]})
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read())
        return data["results"][0]["alternatives"][0]["transcript"]

class GoogleSynthesizer:
    def synthesize(self, text: str):
        body = json.dumps({
            "input": {"text": text},
            "voice": {"languageCode": "en-US"},
            "audioConfig": {"audioEncoding": "MP3"},
        }).encode()
        req = urllib.request.Request(
            "https://texttospeech.googleapis.com/v1/text:synthesize",
            data=body, method="POST",
            headers={"Content-Type": "application/json",
                     "x-goog-api-key": os.environ["GOOGLE_API_KEY"]})
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read())
        yield base64.b64decode(data["audioContent"])
```

Azure speech synthesis (SSML over the REST endpoint; Azure
transcription is an async-job API, so for STT there use the SDK or a
gateway) and fully local stacks are the same shape:

```python
import html, os, subprocess, tempfile
from pathlib import Path

class AzureSynthesizer:
    def synthesize(self, text: str):
        ssml = ('<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
                'xml:lang="en-US"><voice name="en-US-JennyNeural">'
                + html.escape(text) + "</voice></speak>").encode()
        req = urllib.request.Request(
            "https://eastus.tts.speech.microsoft.com/cognitiveservices/v1",
            data=ssml, method="POST",
            headers={"Content-Type": "application/ssml+xml",
                     "Ocp-Apim-Subscription-Key": os.environ["AZURE_SPEECH_KEY"],
                     "X-Microsoft-OutputFormat": "audio-16khz-32kbitrate-mono-mp3"})
        with urllib.request.urlopen(req) as resp:
            yield resp.read()

class LocalWhisperTranscriber:            # faster-whisper, no network at all
    def __init__(self, model="base"):
        from faster_whisper import WhisperModel
        self._model = WhisperModel(model)
    def transcribe(self, audio: bytes, mime: str = "audio/wav") -> str:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
            fh.write(audio); path = fh.name
        segments, _info = self._model.transcribe(path)
        return " ".join(s.text for s in segments).strip()

class PiperSynthesizer:                   # piper TTS binary, text in on stdin
    def __init__(self, voice_model: str):
        self.voice_model = voice_model
    def synthesize(self, text: str):
        proc = subprocess.run(["piper", "--model", self.voice_model],
                              input=text.encode(), capture_output=True)
        yield proc.stdout
```

Amazon Polly/Transcribe, DashScope, AssemblyAI and friends follow the
same pattern — REST in, transcript/audio out, wrapped in the two
methods. If a provider is async-job shaped (submit, poll, fetch),
wrap the poll inside `transcribe()`; the session never knows.

## In a workflow

A session is a step like any other node function. Inside a `@flow`
it reads exactly like one — audio in, turn result out, then ordinary
Python branches on it:

```python
from circuitflow import flow

@flow
def voice_turn(input: dict) -> dict:
    result = voice_session(input["audio"])
    if "down" in result["transcript"]:
        return page_oncall({"transcript": result["transcript"]})
    return {"reply": result["reply"], "audio": result["audio"]}
```

And as the front door: `voice_route(session)` is an ordinary flow
callable — payload `{"audio_b64": …, "mime": …}` in,
`{"transcript", "reply", "audio_b64"}` out — so it drops into any
serve dialect or bundle target unchanged, while the voice providers
stay their own deployment choice in `CONFIG["voice"]`:

```python
from circuitflow.serve import build_app
from circuitflow.voice import voice_route

app = build_app({"/voice": voice_route(session)})
```

## Agents with tools: the voice is a front-end, not a brain

The step behind the voice is a real `@agent` — tools, procs, skills,
guardrails and all. `voice_agent(model, tools=[...])` builds one
configured for speech and sentence-streaming. Pass plain functions,
`Tool` specs and whole `@flow` flows by reference in `tools=[...]`;
`@proc` functions need no entry at all — the agent finds every `@proc`
in the module automatically. The transcript goes to an agent that can
*act*, then speaks what it computed:

```python
from circuitflow import proc
from circuitflow.voice import voice_agent

@proc(description="Look up an order by its ID. Use when the user mentions an order number.")
def lookup_order(orderId: str) -> dict:
    """Look up an order by ID."""
    return {"orderId": orderId, "status": "shipped Tuesday"}

def restart_worker(name: str) -> str:
    """Restart a named worker. Confirmation required by the prompt."""
    ...

agent = voice_agent("fast", tools=[restart_worker])  # lookup_order: auto-discovered @proc
session = VoiceSession(agent, transcriber=stt, synthesizer=tts)

session.turn(wav)     # "where is order 42?" -> tool called -> speaks the answer
for frame in session.stream(wav):   # streamed: speak frames arrive per sentence
    ...
```

Streaming runs the agent while it talks: tokens accumulate in a
thread, complete sentences go to the synthesizer immediately, so the
caller hears the first sentence while the second is still being
computed. `turn()` is the same agent without the threading — a plain
call returning the finished reply.

## Brief, context and abilities

A voice agent needs to know who it is, what it may do, and what is
true right now — the same three things a harness brief carries:

```python
agent = voice_agent(
    "fast",
    brief="You are the shop assistant. You may look up orders "
          "and restart named workers after confirming. You may not "
          "quote prices you did not look up.",
    context=lambda: "caller's open ticket: refund for order 42",
    abilities=["web", "files"],          # granted tool groups, harness-style
    tools=[restart_worker_flow],   # a whole @flow as a tool (@procs need no entry)
)
```

- `brief=` — the standing role (system prompt; `prompt=` alias).
- `context=` — a static string baked into the prompt, or a callable
  evaluated per utterance (account state, the caller's ticket, the
  date) and appended to the material.
- `abilities=` — harness-style grants: `"web"` (search + read),
  `"files"` / `"files-write"` (project read/list/search [+write]
  under `project=`), `"shell"` (under `sandbox=` — see
  [Sandboxing](sandbox.md)).
- `tools=` — your functions by reference, including whole `@flow`
  flows: a flow is a callable, so delegating a spoken command to a
  flow is passing it in this list. `@proc` functions are the
  exception: list nothing — every `@proc` in the agent's module is
  handed over automatically. How the agent calls them is the
  ordinary tool contract — schema from the signature/docstring, one
  call per invocation, results back as tool messages.

## Turn-taking: incomplete utterances

Speech arrives in fragments: a streaming transcriber emits partials
(rewrites) and finals, and callers pause mid-thought ("I want to
restart —" [pause] "— the worker"). Answering the first fragment is
the classic voice bug. `VoiceSession.feed()` runs every fragment
through an `UtteranceAssembler` first and only speaks when the
utterance is complete — terminal punctuation, or a pause of at
least `pause_ms` (default 700) after a final segment that does not
end on a continuation word ("and", "to", "the", …):

```python
session.feed(transcript="I want to restart", pause_after_ms=120)   # None — still thinking
session.feed(transcript="the worker", pause_after_ms=900)          # the completed turn
session.assembler.flush()                                          # caller hung up: force it out
```

Partials (`final=False`) never emit; they replace the pending
partial until a final lands. Feed audio bytes instead of transcripts
and transcription happens inside `feed()` the same way.

Two more guards, because pauses are where voice goes wrong. If the
caller pauses long (`nudge_ms`, default 2500) with an utterance still
pending, `feed()` returns a **nudge** turn — a spoken "take your
time — go on." — once per pending utterance, without ever calling
your step with the fragment. And the built-in voice prompt instructs
the agent itself not to answer or act on a clearly unfinished
utterance if one ever reaches it: reply with a short nudge to
continue instead. Belt and braces, because a misheard half-command
acted on confidently is the worst outcome in voice.

## Utterances: questions, statements, commands

Transcription only turns sound into text — deciding what an
utterance *is* (a question to answer, a statement to note or page
on, a command to execute) is a model judgement, made by a step like
any other classification in a flow. `make_intent_step(model)` builds
that step: an `@agent` forced through JSON to
`{"intent": "question" | "statement" | "command", "topic", "answer"}`.
The flow branches on the label:

```python
from circuitflow import flow, ui
from circuitflow.voice import make_intent_step

understand = make_intent_step("fast")

@flow
def voice_turn(input: dict) -> dict:
    turn = voice_session(input["audio"])
    said = understand(turn["transcript"])
    if said["intent"] == "command":
        if ui.confirm("Execute: %s?" % said["topic"]):   # park it: see In production
            return execute(said)
        return {"action": "declined"}
    if said["intent"] == "question":
        return speak(said["answer"])
    return log_statement(said)                            # statements page, ticket, note
```

Utterance boundaries come from the audio: one clip, one push-to-talk
segment, or one final segment from a streaming transcriber (wrap the
provider's finals as your transcriber's return and each becomes a
turn). Commands deserve the confirm — a misheard command that parks
for a person is a feature, not friction.

## Remote callers: events, not audio

When the caller is remote — a browser, a phone, another service —
you never touch their microphone. You receive *events*: partial and
final transcripts (browser speech recognition, a streaming STT
provider on their side), pauses, hangups. `voice_event_route(session)`
is the receiving end, shaped for any serve dialect:

```python
from circuitflow.serve import build_app
from circuitflow.voice import voice_event_route

app = build_app({"/voice": voice_event_route(session)})
```

```json
POST /voice  {"type": "partial", "text": "I want to restart…"}
→ {"type": "pending"}
POST /voice  {"type": "final", "text": "the worker", "pause_after_ms": 900}
→ {"type": "turn", "transcript": "…", "reply": "…", "audio_b64": "…"}
```

For a live feel, `voice_websocket(session)` is a FastAPI websocket
handler for the same events (register: `app.websocket("/voice")(handler)`).

A complete browser client — opens the mic, streams recognition
events up, plays the agent's spoken reply back (server audio if the
turn carries it, browser `speechSynthesis` otherwise, so the reply
voice can be a platform voice when you configure none server-side):

```html
<button id="talk">🎙 Talk</button>
<script>
const talk = document.getElementById("talk");

async function postEvent(payload) {
  const res = await fetch("/voice", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload),
  });
  return res.json();
}

function playReply(turn) {
  if (turn.audio_b64) {
    const bytes = Uint8Array.from(atob(turn.audio_b64), (c) => c.charCodeAt(0));
    const url = URL.createObjectURL(new Blob([bytes], {type: "audio/mpeg"}));
    new Audio(url).play();
  } else if (turn.reply) {
    speechSynthesis.speak(new SpeechSynthesisUtterance(turn.reply));
  }
}

talk.onclick = () => {
  const recog = new (window.SpeechRecognition || window.webkitSpeechRecognition)();
  recog.interimResults = true;
  recog.onresult = async (e) => {
    const r = e.results[e.results.length - 1];
    const turn = await postEvent({
      type: r.isFinal ? "final" : "partial",
      text: r[0].transcript,
      pause_after_ms: r.isFinal ? 900 : 0,
    });
    if (turn.type === "turn" || turn.type === "nudge") playReply(turn);
  };
  recog.start();
};
</script>
```

That client logic ships as a dependency-free browser library,
`clients/voice-client.js` in the repository — served with this docs
site as `/voice-client.js`, or from a CDN once a release is tagged:

```html
<script src="https://cdn.jsdelivr.net/gh/johnwylie70/CircuitFlow@v1.0.0/clients/voice-client.js"></script>
<script>
  const voice = new CircuitFlowVoice({url: "/voice", transport: "ws"});
  voice.greet();  // plays the configured greeting (below) on connect
  talkBtn.onclick = () => voice.startRecognition();
</script>
```

The library covers both transports (POST events or websocket),
push-to-talk raw clips (`startClip()` on press, release to finish
the turn), greeting playback, and reply playback (server audio or
browser voices). It also carries the same protections as the local
mic loop: `onEvent` diagnostics (`debug: true` for console output,
off by default) and recognition gated while a reply plays
(`gatePlayback`, default on), so the browser never transcribes the
agent's own speakers.

No browser recognition (raw audio instead)? Record a clip with
`MediaRecorder`, base64 it, and post `{"audio_b64": …, "mime": …}` —
transcription happens server-side (the `voice_route` shape from
[In a workflow](#in-a-workflow)), and the reply plays the same way.

## Local microphone, local model

On the machine where the caller sits, you can skip the network
entirely: `listen_local(session)` captures the microphone
(sounddevice), endpoints on energy pauses, and drives the same
session — paired with `LocalWhisperTranscriber` (faster-whisper,
model on disk) it is a fully offline voice agent:

```bash
pip install circuitflow[voice-local]
```

```python
from circuitflow.voice import LocalWhisperTranscriber, VoiceSession, listen_local

session = VoiceSession(agent, transcriber=LocalWhisperTranscriber("base"),
                       synthesizer=piper)
turns = listen_local(session)   # blocks; Ctrl-C stops; turns are the dicts
```

`on_turn(result)` fires the moment each reply completes — play it
while still listening, so the conversation stays live — and
`on_event({...})` streams diagnostics (`listening`, `level`,
`speech_start`/`speech_end`, `pending`, turn/nudge, `finished`) for
watching endpointing happen. Voice activity is RMS against an
adaptive noise floor, not a fixed level, so quiet speech in a noisy
room still registers. Ending flushes any pending utterance into a
final turn (`session.finish()`) instead of dropping it.

Both halves fail with a named error naming the extra when their
library is absent — never a silent no-op. A runnable version of the
whole loop lives in the repository as `examples/voice_demo.py`
(greeting → mic → tool calls → spoken replies; `--debug` turns the
diagnostics on, `--no-play` keeps replies off the speakers).

Two local-mic realities, handled: while a reply is playing through
speakers the mic is **gated** (`gate_playback=True` default) —
otherwise it transcribes the agent's own voice and loops talking to
itself. Half-duplex is the safe default for speaker+mic on one
device; disable it with headphones. And pin the recognition language
(`language="en"` on the transcriber) — per-clip auto-detection drifts
when it hears playback in another register.

## Voices by provider

The synthesizer decides the voice; each provider names voices
differently. The models in `CONFIG["voice"]["tts"]` are the same
kwargs these constructors take:

| Provider | Voice selection | Example |
|---|---|---|
| OpenAI-compatible | `voice=` name (`alloy`, `echo`, `fable`, `onyx`, `nova`, `shimmer`, …) + `model=` (`tts-1`, `gpt-4o-mini-tts`) | `OpenAICompatSynthesizer("gpt-4o-mini-tts", voice="onyx", key_env="OPENAI_API_KEY")` |
| ElevenLabs | `voice_id=` (from their voice library) + `model=` | `ElevenLabsSynthesizer("voice_123", key_env="ELEVENLABS_API_KEY")` |
| Deepgram Aura | `model=` names the voice (`aura-2-thalia-en`, `aura-2-andromeda-en`, …) | `DeepgramSynthesizer("aura-2-andromeda-en", key_env="DEEPGRAM_API_KEY")` |
| Google (custom) | `voice: {languageCode, name}` e.g. `en-US-Neural2-C` | in the custom class above |
| Azure (custom) | SSML `<voice name="en-US-JennyNeural">` | in the custom class above |
| Local (Piper) | the voice model file path | `PiperSynthesizer(workdir / "en_US-lessac.onnx")` |
| Browser | `speechSynthesis.getVoices()`, pick by `lang`/name | client-side only, see the example above |

Browser voices deserve a word: every platform ships its own default
voices (Samantha on macOS/iOS, Google US English on Chrome, Microsoft
voices on Windows), enumerable client-side — free and offline, but
inconsistent across platforms. Server TTS is the choice when the
voice is part of the product: same voice on every caller's device,
every time.

## Scope

Turn-based voice: a clip in, an answer out. Duplex realtime agents
(live interruption, barge-in, sub-second latency over websockets)
are a different transport — wrap a provider's realtime API as a tool
inside a flow when you need one. See [Migration](migration.md).

## Reference

| Name | What it is |
|---|---|
| `VoiceSession(step, *, transcriber, synthesizer, greeting=None, nudge_ms=2500)` | `turn(audio, mime="audio/wav", synthesize=True)` → `{transcript, reply, audio}`; `stream(audio)` → frames; `feed(...)` → turn/nudge/None; `greet()` → spoken `greeting` turn (also lands in `.history`); routes accept `{"type": "greet"}` |
| `OpenAICompatTranscriber(model="whisper-1", *, base_url, api_key, key_env, timeout)` | `transcribe(audio, mime)` → text |
| `OpenAICompatSynthesizer(model="tts-1", voice="alloy", *, base_url, api_key, key_env, response_format, timeout)` | `synthesize(text)` → audio chunk iterator |
| `voice_from_config(CONFIG, step)` | `CONFIG["voice"]["stt"/"tts"]` → ready session |
| `make_intent_step(model)` | `@agent` step: transcript → `{intent, topic, answer}` JSON |
| `voice_route(session)` / `voice_event_route(session)` / `voice_websocket(session)` | serve-ready callables: audio clips in / remote events in → turn dicts out |
| `LocalWhisperTranscriber(model)` / `listen_local(session, …)` | offline mic loop (`circuitflow[voice-local]`) |
| `voice_agent(model, *, brief, context, abilities, project, sandbox, tools, skills, input_guards, output_guards)` | `@agent` built for voice: callable step + `.stream(text)` sentence iterator |
| `UtteranceAssembler(pause_ms=700)` | fragments in, whole utterances out: `feed(text, *, final, pause_after_ms)`, `flush()`; `VoiceSession.feed(...)` turns only on completion |
| `DeepgramTranscriber` / `DeepgramSynthesizer` | Deepgram prerecorded STT / Aura TTS (`key_env=`/`api_key=`, none assumed) |
| `ElevenLabsTranscriber` / `ElevenLabsSynthesizer(voice_id)` | ElevenLabs Scribe STT / TTS |
