# Voice

```python
from circuitflow import agent
from circuitflow.voice import VoiceSession, OpenAICompatTranscriber, OpenAICompatSynthesizer

@agent(model="fast")
def answer(text: str) -> str:
    'Answer the caller briefly.'

session = VoiceSession(
    answer,
    transcriber=OpenAICompatTranscriber(key_env="OPENAI_API_KEY"),
    synthesizer=OpenAICompatSynthesizer(key_env="OPENAI_API_KEY"),
)
result = session.turn(wav_bytes)                # {"transcript", "reply", "audio"}
```

A voice turn decomposes the same way everywhere: speech to text, your
step answers, text back to speech. `VoiceSession` is that shape with
history kept for you — `session.history` accumulates text turns
across calls, so the step sees context if you pass it in.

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

## Scope

Turn-based voice: a clip in, an answer out. Duplex realtime agents
(live interruption, barge-in, sub-second latency over websockets)
are a different transport — wrap a provider's realtime API as a tool
inside a flow when you need one. See [Migration](migration.md).

## Reference

| Name | What it is |
|---|---|
| `VoiceSession(step, *, transcriber, synthesizer)` | `turn(audio, mime="audio/wav", synthesize=True)` → `{transcript, reply, audio}`; `stream(audio)` → transcript/reply/audio frames; `.history` |
| `OpenAICompatTranscriber(model="whisper-1", *, base_url, api_key, key_env, timeout)` | `transcribe(audio, mime)` → text |
| `OpenAICompatSynthesizer(model="tts-1", voice="alloy", *, base_url, api_key, key_env, response_format, timeout)` | `synthesize(text)` → audio chunk iterator |
| `voice_from_config(CONFIG, step)` | `CONFIG["voice"]["stt"/"tts"]` → ready session |
