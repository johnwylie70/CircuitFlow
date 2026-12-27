"""A small OpenAI-compatible chat server backed by transformers (+ PEFT adapter).

Used as the ``transformers`` serving runtime on machines where no external
server binary is installed (for example Windows/CUDA with the HF backend).

    python -m circuitflow_finetune.hfserver --model Qwen/Qwen3-0.6B \
        --adapter ./bundle/outputs/adapter --port 8080
"""

from __future__ import annotations

import argparse
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional


def _build_server(model_id: str, adapter: Optional[str], host: str, port: int) -> ThreadingHTTPServer:
    import torch  # type: ignore
    from transformers import AutoModelForCausalLM, AutoTokenizer  # type: ignore

    tokenizer = AutoTokenizer.from_pretrained(model_id)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    use_cuda = torch.cuda.is_available()
    dtype = torch.bfloat16 if use_cuda else torch.float32
    try:
        model = AutoModelForCausalLM.from_pretrained(model_id, dtype=dtype)
    except TypeError:
        model = AutoModelForCausalLM.from_pretrained(model_id, torch_dtype=dtype)
    if adapter:
        try:
            from peft import PeftModel  # type: ignore
        except ImportError as exc:  # pragma: no cover - env dependent
            raise SystemExit("serving a tuned adapter needs peft: pip install peft") from exc
        model = PeftModel.from_pretrained(model, adapter)
    device = "cuda" if use_cuda else ("mps" if getattr(getattr(torch.backends, "mps", None), "is_available", lambda: False)() else "cpu")
    model.to(device)
    model.eval()
    lock = threading.Lock()
    served = "circuitflow-tuned" if adapter else model_id

    def complete(messages: List[Dict[str, Any]], max_tokens: int, temperature: float) -> str:
        try:
            prompt = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        except Exception:
            prompt = "".join("%s: %s\n" % (m.get("role", "user"), m.get("content", "")) for m in messages)
            prompt += "assistant: "
        inputs = tokenizer(prompt, return_tensors="pt").to(device)
        with lock, torch.no_grad():
            output = model.generate(
                **inputs,
                max_new_tokens=max(1, int(max_tokens)),
                do_sample=float(temperature) > 0,
                temperature=float(temperature) if float(temperature) > 0 else None,
                pad_token_id=tokenizer.pad_token_id,
            )
        new_tokens = output[0][inputs["input_ids"].shape[1]:]
        text = str(tokenizer.decode(new_tokens, skip_special_tokens=True)).strip()
        # Reasoning wrappers (e.g. Qwen3's empty think block) are not part of the answer.
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        return text

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass

        def _send(self, payload: Dict[str, Any], status: int = 200) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if self.path in ("/v1/models", "/models"):
                self._send({"object": "list", "data": [{"id": served, "object": "model", "created": int(time.time()), "owned_by": "circuitflow"}]})
            elif self.path in ("/health", "/"):
                self._send({"status": "ok", "model": served})
            else:
                self._send({"error": "not found"}, 404)

        def do_POST(self) -> None:  # noqa: N802
            if self.path not in ("/v1/chat/completions", "/chat/completions"):
                self._send({"error": "not found"}, 404)
                return
            try:
                length = int(self.headers.get("Content-Length", 0) or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                messages = body.get("messages") or []
                max_tokens = int(body.get("max_tokens", 256) or 256)
                temperature = float(body.get("temperature", 0.0) or 0.0)
                content = complete(messages, max_tokens, temperature)
                self._send({
                    "id": "chatcmpl-circuitflow",
                    "object": "chat.completion",
                    "created": int(time.time()),
                    "model": body.get("model") or served,
                    "choices": [{
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": "stop",
                    }],
                })
            except Exception as exc:  # noqa: BLE001
                self._send({"error": str(exc)}, 500)

    return ThreadingHTTPServer((host, port), Handler)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m circuitflow_finetune.hfserver")
    parser.add_argument("--model", required=True)
    parser.add_argument("--adapter", default=None)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args(argv)
    server = _build_server(args.model, args.adapter, args.host, args.port)
    print("serving %s on http://%s:%d/v1" % (args.model, args.host, args.port), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
