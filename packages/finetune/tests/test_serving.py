"""Tests for local model server lifecycle: commands, start/ready/stop, auto-eval."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from circuitflow_finetune import (
    FineTuneJob,
    ModelServer,
    ServerError,
    available_runtimes,
    build_server_command,
    fine_tune,
    pick_runtime,
    serve,
)
from circuitflow_finetune.serving import running

FAKE_SERVER = r"""
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

port = int(sys.argv[1])
reply = sys.argv[2] if len(sys.argv) > 2 else "track_order"

class Handler(BaseHTTPRequestHandler):
    def _send(self, payload):
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/v1/models", "/health"):
            self._send({"data": [{"id": "fake"}]})
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        if self.path == "/v1/chat/completions":
            self._send({"choices": [{"message": {"role": "assistant", "content": reply}}]})
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass

HTTPServer(("127.0.0.1", port), Handler).serve_forever()
"""


def fake_command(reply: str = "track_order"):
    return [sys.executable, "-c", FAKE_SERVER, "{port}", reply]


# -------------------------------------------------------------- commands


def test_build_command_per_runtime(monkeypatch):
    monkeypatch.setattr("circuitflow_finetune.serving.shutil.which", lambda name: "/usr/bin/llama-server" if name == "llama-server" else None)
    mlx = build_server_command("mlx", "Qwen/Qwen3-0.6B", adapter="/a", port=8081)
    assert mlx[1:4] == ["-m", "mlx_lm", "server"] or mlx[1:4] == ["-m", "mlx_lm", "server"]
    assert "--model" in mlx and "Qwen/Qwen3-0.6B" in mlx and "--adapter-path" in mlx and "/a" in mlx
    assert "--port" in mlx and "8081" in mlx

    llamacpp = build_server_command("llamacpp", "model.gguf", adapter="adapter.gguf", port=8082)
    assert llamacpp[0] == "llama-server" and "-m" in llamacpp and "--lora" in llamacpp

    vllm = build_server_command("vllm", "Qwen/Qwen3-8B", adapter="/adapter", name="triage", port=8083)
    assert vllm[:2] == ["vllm", "serve"] and "--enable-lora" in vllm
    assert "--lora-modules" in vllm and "triage=/adapter" in vllm

    ollama = build_server_command("ollama", "Qwen/Qwen3-4B", adapter="/adapter", name="triage")
    assert ollama[:2] == ["ollama", "create"] and "triage" in ollama

    hf = build_server_command("transformers", "Qwen/Qwen3-0.6B", adapter="/adapter", port=8084)
    assert hf[1:4] == ["-m", "circuitflow_finetune.hfserver", "--model"]
    assert "--adapter" in hf and "/adapter" in hf and "8084" in hf

    custom = build_server_command(
        "custom", "m", adapter="/ad", port=9000, host="0.0.0.0",
        command=[sys.executable, "-c", "print('{model} {adapter} {host} {port}')"],
    )
    assert custom[2:] == ["print('m /ad 0.0.0.0 9000')"]
    with pytest.raises(ValueError, match="needs command"):
        build_server_command("custom", "m")


def test_pick_runtime_validation(monkeypatch):
    with pytest.raises(ValueError, match="unknown serving runtime"):
        pick_runtime("bogus")
    monkeypatch.setattr("circuitflow_finetune.serving.runtime_available", lambda name: False)
    with pytest.raises(ServerError, match="not available"):
        pick_runtime("llamacpp")
    with pytest.raises(ServerError, match="not available"):
        pick_runtime("auto")


# -------------------------------------------------------------- lifecycle


def test_custom_server_start_ready_binding_and_stop(tmp_path):
    server = ModelServer(
        "fake-base", runtime="custom", command=fake_command(), port=None,
        log_path=tmp_path / "server.log", timeout=10,
    )
    assert server.base_url.startswith("http://127.0.0.1:")
    assert server.served_model  # request model name
    assert server.binding() == {
        "provider": "openai", "base_url": server.base_url, "model": server.served_model,
    }
    assert server.config("triage")["models"]["triage"]["provider"] == "openai"
    with server:
        assert server.process is not None and server.process.poll() is None
        result = server._probe_ready(timeout=2.0)
        assert result is True
    assert server.process is None
    # port is released after stop
    assert server._probe_ready(timeout=0.2) is False


def test_server_that_exits_early_reports_log(tmp_path):
    server = ModelServer(
        "fake-base", runtime="custom",
        command=[sys.executable, "-c", "import sys; print('boom'); sys.exit(3)"],
        log_path=tmp_path / "fail.log", timeout=5,
    )
    with pytest.raises(ServerError, match="exited"):
        server.start()
    assert "boom" in server.log_text


def test_server_readiness_timeout(tmp_path):
    server = ModelServer(
        "fake-base", runtime="custom",
        command=[sys.executable, "-c", "import time; time.sleep(30)"],
        log_path=tmp_path / "hang.log", timeout=0.6,
    )
    with pytest.raises(ServerError, match="did not become ready"):
        server.start()
    server.stop()


def test_serving_same_port_swapped_runtime_stops_cleanly(tmp_path):
    """Stop one server, start another on the same port — the swap workflow."""
    server1 = ModelServer("m1", runtime="custom", port=None, command=fake_command("one"),
                          log_path=tmp_path / "a.log", timeout=10)
    with server1:
        port = server1.port
        assert server1._probe_ready(timeout=2.0)
    server2 = ModelServer("m2", runtime="custom", port=port, command=fake_command("two"),
                          log_path=tmp_path / "b.log", timeout=10)
    with server2:
        assert server2.port == port and server2._probe_ready(timeout=2.0)
    assert not server2._probe_ready(timeout=0.2)


# ------------------------------------------------------------ auto-eval


def test_job_auto_evaluate_starts_and_stops_servers(tmp_path, monkeypatch):
    src = tmp_path / "support.csv"
    src.write_text(
        "name,input,expected\n"
        "q1,Where is my order?,track_order\n"
        "q2,Refund please,refund\n"
        "q3,Cancel plan,cancel\n"
        "q4,Reset password,account\n"
        "q5,Change card,billing\n",
        encoding="utf-8",
    )
    from circuitflow_finetune import read_jsonl

    job = fine_tune("triage", src, kind="evals", out=tmp_path / "bundle", base="fake-base")
    job.build()
    holdout = read_jsonl(tmp_path / "bundle" / "data" / "holdout.jsonl")
    target = holdout[0]["target"]
    created = []

    def fake_serve(self, *, runtime="auto", base=False, port=None, adapter=None, **options):
        server = ModelServer(
            "fake-base", runtime="custom", command=fake_command(target),
            log_path=tmp_path / ("base.log" if base else "tuned.log"), timeout=10,
        )
        created.append(server)
        return server

    monkeypatch.setattr(FineTuneJob, "serve", fake_serve)
    card = job.evaluate()
    assert len(created) == 2  # tuned + base, each started and stopped
    assert card.tuned.n == 1 and card.tuned.pass_rate == 1.0
    assert card.fit.n == 4
    assert all(server.process is None for server in created)
    assert all(not server._probe_ready(timeout=0.1) for server in created)


def test_serve_context_manager_helper(tmp_path):
    server = serve("fake", runtime="custom", command=fake_command("ok"),
                   log_path=tmp_path / "s.log", timeout=10)
    with running(server):
        assert server._probe_ready(timeout=2.0)
    assert server.process is None
