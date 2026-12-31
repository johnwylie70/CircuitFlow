/*
 * CogerraVoice — the browser half of cogerra.voice.
 *
 * Zero dependencies. Serve this file next to your app (or copy it):
 *
 *   <script src="/voice-client.js"></script>
 *   <script>
 *     const voice = new CogerraVoice({ url: "/voice" });
 *     voice.greet();                       // plays the configured greeting
 *     document.getElementById("talk").onclick = () => voice.startRecognition();
 *   </script>
 *
 * Two transports:
 *   - "http" (default): POST one JSON event per recognition result.
 *   - "ws": one websocket; same payloads, replies streamed back.
 *
 * Speech in: the Web Speech API (`SpeechRecognition`) where the
 * browser offers it; otherwise `recordClip()` captures a raw clip
 * with getUserMedia + MediaRecorder and posts it for server-side
 * transcription. Speech out: server `audio_b64` when the turn carries
 * it, browser `speechSynthesis` for the reply text otherwise.
 *
 * Diagnostics: pass `onEvent(e)` to watch listening/partial/final/
 * pending/turn/nudge/playback events live (or `debug: true` for
 * console output). Recognition is gated while a reply plays
 * (`gatePlayback`, default on) so the mic never transcribes the
 * agent's own speakers.
 */
(function () {
  "use strict";

  function blobToBase64(blob) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).split(",")[1]);
      reader.onerror = reject;
      reader.readAsDataURL(blob);
    });
  }

  class CogerraVoice {
    constructor(options) {
      const opts = options || {};
      this.url = opts.url || "/voice";
      this.transport = opts.transport || "http";
      this.onTurn = opts.onTurn || null;       // (turn) => void
      this.onPending = opts.onPending || null; // (payload) => void
      this.onEvent = opts.onEvent || null;     // (event) => void diagnostics
      this.debug = !!opts.debug;
      this.gatePlayback = opts.gatePlayback !== false;
      this.lang = opts.lang || undefined;
      this._ws = null;
      this._wsWaiters = [];
      this._recognition = null;
      this._wantRecognition = false;
      this._stream = null;
    }

    _emit(event) {
      if (this.onEvent) this.onEvent(event);
      if (this.debug) console.log("[voice]", event.type, event.text || event.transcript || "");
    }

    async _post(payload) {
      const res = await fetch(this.url, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(payload),
      });
      return res.json();
    }

    async connect() {
      // HTTP is stateless; websocket opens eagerly so greet() is instant.
      if (this.transport !== "ws" || this._ws) return;
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const url = this.url.startsWith("ws") ? this.url
        : proto + "://" + location.host + this.url;
      this._ws = new WebSocket(url);
      this._ws.onmessage = (event) => {
        const turn = JSON.parse(event.data);
        const waiter = this._wsWaiters.shift();
        if (waiter) waiter(turn);
        else if (turn.type === "turn" || turn.type === "nudge" || turn.type === "greeting") {
          this.playTurn(turn);
          if (this.onTurn) this.onTurn(turn);
        }
      };
      await new Promise((resolve, reject) => {
        this._ws.onopen = resolve;
        this._ws.onerror = reject;
      });
    }

    async sendEvent(payload) {
      let turn;
      if (this.transport === "ws") {
        await this.connect();
        turn = await new Promise((resolve) => {
          this._wsWaiters.push(resolve);
          this._ws.send(JSON.stringify(payload));
        });
      } else {
        turn = await this._post(payload);
      }
      this._emit({type: turn.type, transcript: turn.transcript || "",
                  reply: turn.reply || ""});
      if (turn.type === "pending") {
        if (this.onPending) this.onPending(payload);
      } else {
        this.playTurn(turn);
        if (this.onTurn) this.onTurn(turn);
      }
      return turn;
    }

    async greet() {
      const turn = await this.sendEvent({type: "greet"});
      return turn && turn.type === "greeting" ? turn : null;
    }

    async sendAudioBlob(blob, mime) {
      const turn = await this.sendEvent({
        audio_b64: await blobToBase64(blob),
        mime: mime || blob.type || "audio/webm",
      });
      return turn;
    }

    playTurn(turn) {
      if (!turn) return;
      const resume = () => {
        this._playing = false;
        this._emit({type: "playback_end"});
        if (this.gatePlayback && this._wantRecognition && !this._recognition) {
          this.startRecognition();
        }
      };
      const gate = () => {
        this._playing = true;
        this._emit({type: "playback_start"});
        if (this.gatePlayback && this._recognition) {
          this._wantRecognition = true;
          this._recognition.stop();  // onend clears _recognition
        }
      };
      if (turn.audio_b64) {
        gate();
        const bytes = Uint8Array.from(atob(turn.audio_b64), (c) => c.charCodeAt(0));
        const url = URL.createObjectURL(new Blob([bytes], {type: "audio/mpeg"}));
        const audio = new Audio(url);
        audio.onended = resume;
        audio.onerror = resume;
        audio.play().catch(resume);
      } else if (turn.reply) {
        gate();
        const utterance = new SpeechSynthesisUtterance(turn.reply);
        utterance.onend = resume;
        utterance.onerror = resume;
        speechSynthesis.speak(utterance);
      }
    }

    // Browser speech recognition -> events. Returns the recognition
    // object (call .stop() to end). Throws where unsupported — use
    // recordClip() there.
    startRecognition() {
      const Ctor = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!Ctor) throw new Error(
        "SpeechRecognition unavailable in this browser — use recordClip()");
      const recog = new Ctor();
      recog.interimResults = true;
      if (this.lang) recog.lang = this.lang;
      recog.onresult = (event) => {
        const r = event.results[event.results.length - 1];
        this._emit({type: r.isFinal ? "final" : "partial",
                    text: r[0].transcript});
        this.sendEvent({
          type: r.isFinal ? "final" : "partial",
          text: r[0].transcript,
          pause_after_ms: r.isFinal ? 900 : 0,
        }).catch(() => {});
      };
      recog.onerror = () => {};
      recog.onend = () => {
        this._recognition = null;
        if (!this._playing) this._wantRecognition = false;
      };
      this._recognition = recog;
      this._wantRecognition = true;
      this._emit({type: "listening"});
      recog.start();
      return recog;
    }

    stopRecognition() {
      this._wantRecognition = false;
      if (this._recognition) this._recognition.stop();
    }

    // Push-to-talk raw clip: press starts, release finishes the turn.
    //   const release = await voice.startClip();
    //   talkBtn.onpointerup = release;   // resolves to the turn (and plays it)
    async startClip() {
      this._stream = await navigator.mediaDevices.getUserMedia({audio: true});
      const recorder = new MediaRecorder(this._stream);
      const chunks = [];
      recorder.ondataavailable = (e) => chunks.push(e.data);
      const stopped = new Promise((resolve) => { recorder.onstop = resolve; });
      recorder.start();
      return async () => {
        recorder.stop();
        await stopped;
        this._stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(chunks, {type: recorder.mimeType || "audio/webm"});
        return this.sendAudioBlob(blob, blob.type);
      };
    }

    stop() {
      this.stopRecognition();
      if (this._ws) this._ws.close();
      this._ws = null;
    }
  }

  if (typeof window !== "undefined") {
    window.CogerraVoice = CogerraVoice;
    // Legacy global kept during the rename.
    window.CircuitFlowVoice = CogerraVoice;
  }
  if (typeof module !== "undefined" && module.exports) module.exports = CogerraVoice;
})();
