"""Live voice demo — greeting, mic listening, tool calls, spoken replies.

    pip install circuitflow[voice-local]     # sounddevice (+ faster-whisper if local STT)
    export OPENAI_API_KEY=sk-...             # your key, env only
    python examples/voice_demo.py            # mic mode (default; in a repo checkout: PYTHONPATH=src python ...)
    python examples/voice_demo.py --file question.mp3 --no-play
    python examples/voice_demo.py --debug    # live endpointing diagnostics
    circuitflow run examples/voice_demo.py --input '{"audio_b64": "..."}'  # @flow entry, JSON in/out

What happens: the agent greets you through the speakers, listens on
this machine's microphone, and answers — calling lookup_order /
restart_worker (a whole @flow used as a tool) when your words ask for
them, then confirms out loud. Try:

    "where is order forty two?"
    "restart worker w1"
    "tell me about order number one, then say goodbye"

Diagnostics (`--debug`) print every listen event as it happens:
level, speech_start/end, pending fragments, turns. Off by default.
Replies play through the speakers unless `--no-play` (the mic is
gated during playback either way when playing via callback).
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from circuitflow import agent, flow, models, proc
from circuitflow.voice import (
    OpenAICompatSynthesizer,
    OpenAICompatTranscriber,
    VoiceAgent,
    VoiceSession,
    listen_local,
)


# The reasoning model. The @agent below (model="fast") resolves this binding:
# gpt-4o-mini is the brain (understanding, tool calls, reply text).
# Swap in any binding — local, CLI agent, another provider. Speech is
# separate services below (transcriber/synthesizer), not this model.
CONFIG = {"models": {"fast": {"provider": "openai", "model": "gpt-4o-mini",
                              "key": "OPENAI_API_KEY"}}}
models.configure(CONFIG)

DEBUG = False


def log(message: str) -> None:
    """Demo chatter: heard/said/tool lines print only under --debug."""
    if DEBUG:
        print(message, flush=True)


@proc(description="Look up an order by its ID. Use when the user mentions an order number.")
def lookup_order(orderId: str) -> dict:
    """Look up an order by ID."""
    log(f"  [TOOL] lookup_order({orderId!r})")
    return {"orderId": orderId, "status": "shipped Tuesday"}


def build_session() -> VoiceSession:
    """The demo's voice session: modeled agent (below) + speech + greeting."""
    agent = VoiceAgent(respond_fn, _deltas)
    return VoiceSession(
        agent,
        transcriber=OpenAICompatTranscriber(key_env="OPENAI_API_KEY",
                                            language="en"),
        synthesizer=OpenAICompatSynthesizer(key_env="OPENAI_API_KEY"),
        greeting="Hello, thanks for visiting the shop. "
                 "Ask me about an order, or tell me to restart a worker.",
    )


def hear_caller(input: dict) -> str:
    """Decode the clip and transcribe it (the Hear Caller step)."""
    import base64

    session = build_session()
    return session.transcriber.transcribe(
        base64.b64decode(input["audio_b64"]),
        input.get("mime") or "audio/mpeg")


def speak_reply(text: str) -> str:
    """Synthesize the reply; returns base64 audio (the Reply step)."""
    import base64

    session = build_session()
    return base64.b64encode(b"".join(session.synthesizer.synthesize(text))).decode("ascii")


# One spoken turn through the agent, as a workflow.
# Input: {"audio_b64": ..., "mime": "audio/mpeg"} (a recorded clip).
# Output: {"transcript", "reply", "audio_b64"} — the same turn the
# live mic loop below runs, in flow form: this is the entry point
# Studio's preview draws, and the shape `circuitflow run` executes.
# (No body docstring: generated flows carry none, and the Studio
# preview was spending the docstring as an empty opaque node.)
# Two @flows, two different jobs (plus lookup_order, a @proc the agent
# calls with no wiring):
#   voice_turn      — the ENTRY flow: one spoken turn in, one out.
#                     This is what Studio draws and `circuitflow run` runs.
#   restart_worker  — a TOOL flow: not an entry point; the voice agent
#                     calls it mid-conversation when asked to restart.
# (Transport is the local microphone / posted events / audio files —
# nothing here is telephony; "shop" is just the demo persona.)
@flow
def voice_turn(input: dict) -> dict:
    # node: Hear Caller ->
    transcript = hear_caller(input)

    # node: Respond ->
    reply = respond_fn(transcript)

    # node: Reply ->
    return {"transcript": transcript, "reply": reply,
            "audio_b64": speak_reply(reply)}


@flow
def restart_worker(input: dict) -> dict:
    """Restart a named worker (a whole flow, called as a tool)."""
    log(f"  [FLOW TOOL] restart_worker({input.get('name')!r}) executed")
    return {"restarted": input.get("name")}


import queue as _queue

_deltas: _queue.Queue = _queue.Queue()


# The modeled agent: a plain @agent at top level (this is the node
# Studio draws). lookup_order needs no tools= entry — it is a @proc above,
# and the lib hands every @proc in this module to the agent automatically.
# restart_worker is listed explicitly: it is a whole @flow used as a tool.
# on_token feeds VoiceAgent.stream() sentence-by-sentence TTS.
@agent(model="fast", tools=[restart_worker], on_token=_deltas.put)
def respond_fn(text: str) -> str:
    """You are the shop assistant. Answer briefly in speech. Use
    lookup_order for order questions and restart_worker to restart a
    worker. Confirm what was done after any tool call."""


def play(mp3: bytes, label: str) -> None:
    path = "/tmp/voice-demo-%s.mp3" % label
    Path(path).write_bytes(mp3)
    log(f"  [speakers: {label} -> {path}]")
    subprocess.run(["afplay", path], check=False)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", default=None,
                        help="transcribe this audio file once instead of listening")
    parser.add_argument("--mic-seconds", type=float, default=45,
                        help="listening window in mic mode (default 45)")
    parser.add_argument("--debug", action="store_true",
                        help="print live endpointing diagnostics")
    parser.add_argument("--no-play", action="store_true",
                        help="do not play replies through speakers")
    parser.add_argument("--language", default="en",
                        help="pin transcription language (default: en)")
    args = parser.parse_args(argv)
    global DEBUG
    DEBUG = args.debug

    session = build_session()

    def on_event(event):
        if args.debug:
            print(f"[diag] {event}", flush=True)

    counter = {"n": 0}

    def play_handler(turn):
        counter["n"] += 1
        if turn.get("audio") and not args.no_play:
            play(turn["audio"], "live%d" % counter["n"])

    def log_handler(turn):
        log(" heard: %s" % turn.get("transcript"))
        log(" said:  %s" % turn.get("reply"))

    # Handlers are optional and composable: playback + logging here;
    # add persistence/analytics the same way (see docs/voice.md).
    turn_handlers = [play_handler, log_handler]

    greeted = session.greet()
    print("=== AGENT GREETING ===", flush=True)
    if greeted and greeted.get("audio") and not args.no_play:
        play(greeted["audio"], "greeting")
    else:
        print(" ", greeted["reply"] if greeted else "(no greeting)", flush=True)

    if args.file:
        audio = Path(args.file).read_bytes()
        mime = "audio/mpeg" if args.file.endswith(".mp3") else "audio/wav"
        result = session.turn(audio, mime)
        log("heard: %r" % result["transcript"])
        log("said:  %r" % result["reply"])
        for handler in turn_handlers:
            handler(result)
        return 0

    print(f"=== LISTENING {args.mic_seconds:g}s — speak a test phrase ===",
          flush=True)
    turns = listen_local(session, max_seconds=args.mic_seconds,
                           on_turn=turn_handlers,
                           on_event=on_event if args.debug else None)
    print(f"demo done: {len(turns)} turn(s)")
    return 0


# Two ways in, by design:
#   circuitflow run examples/voice_demo.py --input '{"audio_b64": "..."}'
#       -> executes the voice_turn @flow entry (JSON in/out; Studio's
#          preview and the CLI runner both start there).
#   python examples/voice_demo.py [--mic | --file X] [--debug] [--no-play]
#       -> this CLI main: interactive mic loop / one-file turn with
#          spoken playback. The __main__ guard belongs to this path only.
if __name__ == "__main__":
    raise SystemExit(main())

LAYOUT = {
    "voice_turn": {
        "__start__": {"pos": [0, 5]},
        "Respond": {"pos": [520, 296]},
        "restart_worker": {"pos": [1109, -7]},
    },
}
