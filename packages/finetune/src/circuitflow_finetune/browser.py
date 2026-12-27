"""Reference browser chat for an exported model (static HTML + JS, wllama/WASM).

    from circuitflow_finetune import build_chat_site, vendor_wllama
    vendor_wllama("site/models/support-routing")      # optional: offline wllama runtime
    build_chat_site("site/models/support-routing")
    from circuitflow_finetune import serve_chat_site
    serve_chat_site("site/models/support-routing", port=8080)

The page reads ``manifest.json`` next to it, fetches the selected GGUF and
runs it in the browser with wllama (llama.cpp compiled to WebAssembly). wllama
is loaded from ``./wllama/`` when vendored, otherwise from the pinned CDN.
This is a reference chat UI, not a production web app.
"""

from __future__ import annotations

import functools
import http.server
import json
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional

WLLAMA_VERSION = "4.1.0"
_WLLAMA_BASE = "https://unpkg.com/@wllama/wllama@%s/esm/" % WLLAMA_VERSION

_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; font: 15px/1.5 system-ui, -apple-system, Segoe UI, sans-serif; background: #0b0c0e; color: #e5e7eb; }
  main { max-width: 820px; margin: 0 auto; padding: 22px 20px; display: flex; flex-direction: column; height: 100vh; }
  header { display: flex; justify-content: space-between; align-items: baseline; gap: 12px; border-bottom: 1px solid #1f2937; padding-bottom: 10px; }
  h1 { font-size: 19px; margin: 0; letter-spacing: -0.01em; }
  #status { font-size: 12px; color: #94a3b8; }
  #log { flex: 1; overflow-y: auto; margin: 16px 0; display: flex; flex-direction: column; gap: 10px; }
  .msg { white-space: pre-wrap; padding: 11px 14px; border-radius: 12px; max-width: 88%; }
  .user { align-self: flex-end; background: #1d4ed8; color: #f8fafc; }
  .assistant { align-self: flex-start; background: #1f2937; }
  .system { align-self: center; background: transparent; color: #64748b; font-size: 12px; padding: 0; }
  form { display: flex; gap: 8px; }
  textarea { flex: 1; min-height: 46px; max-height: 140px; resize: vertical; border-radius: 9px; border: 1px solid #334155; background: #111827; color: inherit; padding: 9px 12px; font: inherit; }
  button { border: 0; border-radius: 9px; padding: 0 18px; background: #2563eb; color: white; font: inherit; cursor: pointer; }
  button:disabled { opacity: .5; cursor: default; }
  code { color: #93c5fd; }
  footer { margin-top: 9px; font-size: 12px; color: #64748b; }
</style>
</head>
<body>
<main>
  <header><h1 id="title">__TITLE__</h1><span id="status">loading manifest…</span></header>
  <section id="log"></section>
  <form id="form">
    <textarea id="input" placeholder="Ask the tuned model something…" rows="1"></textarea>
    <button id="send" type="submit" disabled>Send</button>
  </form>
  <footer>Runs locally in your browser via WebAssembly. Model: <code id="model"></code> — prompts and responses never leave this device.</footer>
</main>
<script type="module">
const SYSTEM = __SYSTEM_PROMPT__;
const logEl = document.getElementById('log');
const statusEl = document.getElementById('status');
const inputEl = document.getElementById('input');
const sendEl = document.getElementById('send');
let wllama = null;
const history = [];

function add(role, text) {
  const el = document.createElement('div');
  el.className = 'msg ' + role;
  el.textContent = text;
  logEl.appendChild(el);
  logEl.scrollTop = logEl.scrollHeight;
  return el;
}

async function loadWllama() {
  let mod, wasmPath;
  try {
    mod = await import('./wllama/index.js');
    wasmPath = './wllama/wllama.wasm';
  } catch (_local) {
    mod = await import('__WLLAMA_CDN__index.js');
    wasmPath = '__WLLAMA_CDN__wasm/wllama.wasm';
  }
  return new mod.Wllama({ default: wasmPath });
}

try {
  const manifest = await (await fetch('./manifest.json')).json();
  const chat = manifest.chat || {};
  document.getElementById('title').textContent = chat.title || manifest.name || '__TITLE__';
  const modelFile = manifest.gguf || chat.model_file;
  document.getElementById('model').textContent = modelFile || 'unknown';
  if (chat.system_prompt) add('system', chat.system_prompt);
  if (!modelFile) throw new Error('manifest has no GGUF variant; export one and deploy(target="wasm")');
  statusEl.textContent = 'loading runtime…';
  wllama = await loadWllama();
  statusEl.textContent = 'loading model (' + modelFile + ')…';
  await wllama.loadModelFromUrl('./' + modelFile, { n_ctx: manifest.context || 2048 });
  statusEl.textContent = 'ready — running locally';
  sendEl.disabled = false;
  inputEl.focus();
} catch (err) {
  statusEl.textContent = 'error: ' + err.message;
  console.error(err);
}

document.getElementById('form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const text = inputEl.value.trim();
  if (!text || !wllama) return;
  inputEl.value = '';
  add('user', text);
  const messages = [];
  if (SYSTEM) messages.push({ role: 'system', content: SYSTEM });
  messages.push(...history, { role: 'user', content: text });
  const bubble = add('assistant', '…');
  sendEl.disabled = true;
  statusEl.textContent = 'generating…';
  try {
    const result = await wllama.createChatCompletion({
      messages,
      max_tokens: 128,
      temperature: 0.2,
      top_k: 40,
      top_p: 0.95,
      onNewToken: (_token, piece) => {
        if (bubble.textContent === '…') bubble.textContent = '';
        bubble.textContent += piece;
        logEl.scrollTop = logEl.scrollHeight;
      },
    });
    let answer = (result?.choices?.[0]?.message?.content || bubble.textContent || '').trim();
    if (!answer) answer = '(empty response)';
    bubble.textContent = answer;
    history.push({ role: 'user', content: text }, { role: 'assistant', content: answer });
  } catch (err) {
    bubble.textContent = 'error: ' + err.message;
    console.error(err);
  }
  sendEl.disabled = false;
  statusEl.textContent = 'ready — running locally';
});
</script>
</body>
</html>
"""


def vendor_wllama(model_dir: Any, *, version: str = WLLAMA_VERSION,
                  log: Optional[Callable[[str], None]] = None) -> Path:
    """Download the pinned wllama runtime (index.js + wllama.wasm) next to the chat page.

    Makes the page self-contained/offline; without it the page imports wllama
    from the pinned CDN.
    """
    directory = Path(model_dir) / "wllama"
    directory.mkdir(parents=True, exist_ok=True)
    base = "https://unpkg.com/@wllama/wllama@%s/esm/" % version
    for remote, local_name in (("index.js", "index.js"), ("wasm/wllama.wasm", "wllama.wasm")):
        target = directory / local_name
        if target.is_file() and target.stat().st_size > 1000:
            continue
        if log:
            log("downloading wllama %s" % remote)
        with urllib.request.urlopen(base + remote, timeout=120) as response:
            target.write_bytes(response.read())
    return directory


def build_chat_site(
    model_dir: Any,
    *,
    title: str = "CircuitFlow model chat",
    system_prompt: Optional[str] = None,
    model_file: Optional[str] = None,
    vendor: bool = False,
    log: Optional[Callable[[str], None]] = None,
) -> Path:
    """Write ``index.html`` (reference wllama chat) into a deployed model folder."""
    directory = Path(model_dir)
    manifest_path = directory / "manifest.json"
    manifest: Dict[str, Any] = {}
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    chosen = model_file or manifest.get("gguf")
    if not chosen:
        ggufs = sorted(p.name for p in directory.glob("*.gguf"))
        chosen = ggufs[0] if ggufs else None
    if not chosen:
        raise ValueError(
            "no GGUF in %s — export one (job.export_quant('gguf:q4_k_m')) and deploy(target='wasm') first" % directory
        )
    prompt = "" if system_prompt is None else str(system_prompt)
    manifest.setdefault("chat", {})
    manifest["chat"].update({"title": title, "model_file": chosen, "system_prompt": prompt,
                             "wllama": WLLAMA_VERSION})
    manifest["gguf"] = chosen
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    if vendor:
        vendor_wllama(directory, log=log)
    html = (
        _HTML.replace("__TITLE__", title.replace("<", "&lt;"))
        .replace("__SYSTEM_PROMPT__", json.dumps(prompt))
        .replace("__WLLAMA_CDN__", _WLLAMA_BASE)
    )
    page = directory / "index.html"
    page.write_text(html, encoding="utf-8")
    return page


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        pass


def serve_chat_site(site_dir: Any, *, host: str = "127.0.0.1", port: int = 8080) -> None:
    """Serve a chat site directory over HTTP until Ctrl-C (static files only)."""
    directory = str(Path(site_dir).resolve())
    handler = functools.partial(_QuietHandler, directory=directory)
    server = http.server.ThreadingHTTPServer((host, port), handler)
    print("serving %s at http://%s:%d/  (Ctrl-C to stop)" % (directory, host, port), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
