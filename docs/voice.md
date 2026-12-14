# Voice

```python
from circuitflow import agent
from circuitflow.voice import VoiceSession, OpenAICompatTranscriber, OpenAICompatSynthesizer

@agent(model="fast")
def answer(text: str) -> str:
    'Answer the caller briefly.'

session = VoiceSession(
    answer,
    transcriber=OpenAICompatTranscriber(),      # OPENAI_API_KEY from the env
    synthesizer=OpenAICompatSynthesizer(),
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

Both adapters speak the OpenAI audio API (`/audio/transcriptions`,
`/audio/speech`), so OpenAI itself and every compatible gateway work
by changing `base_url=`; keys come from the environment (`key_env=`,
defaulting to the provider convention), never the file:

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

## The honest boundary

This is **turn-based** voice: a clip in, an answer out. It is not a
duplex realtime websocket agent (live interruption, barge-in,
sub-second latency) — no transport of that kind is hidden inside a
transcription call. If a provider's realtime API is the point, wrap
it as a tool inside a flow and drive it from there; the lib will not
pretend otherwise. See [Migration](migration.md) for the recorded
line.

## Reference

| Name | What it is |
|---|---|
| `VoiceSession(step, *, transcriber, synthesizer)` | `turn(audio, mime="audio/wav", synthesize=True)` → `{transcript, reply, audio}`; `stream(audio)` → transcript/reply/audio frames; `.history` |
| `OpenAICompatTranscriber(model="whisper-1", *, base_url, api_key, key_env, timeout)` | `transcribe(audio, mime)` → text |
| `OpenAICompatSynthesizer(model="tts-1", voice="alloy", *, base_url, api_key, key_env, response_format, timeout)` | `synthesize(text)` → audio chunk iterator |
| `voice_from_config(CONFIG, step)` | `CONFIG["voice"]["stt"/"tts"]` → ready session |
