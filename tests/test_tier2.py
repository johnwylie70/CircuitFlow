"""Tier-2 node backends: database engines, notify channels, vision OCR
delegation, the [docs] named error, and tovec with a real vtracer.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from circuitflow import database, notify, pdf, tovec, vision
from circuitflow.models.base import CircuitFlowError


# ── database ────────────────────────────────────────────────────────────────

def test_sqlite_query_and_execute(tmp_path):
    dbfile = str(tmp_path / "app.db")
    database.execute("CREATE TABLE t (id INTEGER, name TEXT)", file=dbfile)
    database.execute("INSERT INTO t VALUES (?, ?)", (1, "alpha"), file=dbfile)
    database.execute("INSERT INTO t VALUES (?, ?)", (2, "beta"), file=dbfile)
    rows = database.query("SELECT name FROM t WHERE id = ?", (2,), file=dbfile)
    assert rows == [{"name": "beta"}]
    out = database.execute("UPDATE t SET name = ? WHERE id = ?", ("gamma", 1), file=dbfile)
    assert out["rowcount"] == 1


def test_non_sqlite_needs_dsn():
    with pytest.raises(CircuitFlowError, match="dsn"):
        database.query("SELECT 1", engine="postgres")


# ── notify ──────────────────────────────────────────────────────────────────

class _Capture(BaseHTTPRequestHandler):
    received = None

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        type(self).received = json.loads(self.rfile.read(length) or b"{}")
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")


@pytest.fixture()
def webhook():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Capture)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d/hook" % httpd.server_address[1]
    httpd.shutdown()


def test_notify_slack_webhook(webhook):
    out = notify.send("deploy done", channel="slack", webhook_url=webhook)
    assert out == {"channel": "slack", "ok": True, "status": 200}
    assert _Capture.received == {"text": "deploy done"}


def test_notify_missing_credentials_name_the_env(monkeypatch):
    monkeypatch.delenv("SLACK_WEBHOOK_URL", raising=False)
    with pytest.raises(CircuitFlowError, match="SLACK_WEBHOOK_URL"):
        notify.send("hi", channel="slack")
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    with pytest.raises(CircuitFlowError, match="TELEGRAM_BOT_TOKEN"):
        notify.send("hi", channel="telegram", chat_id="42")
    with pytest.raises(CircuitFlowError, match="unsupported channel"):
        notify.send("hi", channel="carrier-pigeon")


# ── vision ──────────────────────────────────────────────────────────────────

def test_ocr_delegates_to_rapidocr(monkeypatch):
    class FakeEngine:
        def __call__(self, image):
            return types.SimpleNamespace(
                txts=("Invoice 42", "Total paid"),
                scores=(0.99, 0.5),
                boxes=[[[0, 0], [9, 0], [9, 4], [0, 4]],
                       [[0, 9], [9, 9], [9, 13], [0, 13]]])
    fake = types.SimpleNamespace(RapidOCR=lambda *a, **k: FakeEngine())
    monkeypatch.setitem(sys.modules, "rapidocr", fake)
    monkeypatch.setattr(vision, "_engine", None)
    from PIL import Image
    out = vision.ocr(Image.new("RGB", (8, 8)))
    assert out["text"] == "Invoice 42\nTotal paid"
    assert out["lines"][0] == {"text": "Invoice 42", "score": 0.99,
                                "box": [[0.0, 0.0], [9.0, 0.0], [9.0, 4.0], [0.0, 4.0]]}


def test_ocr_falls_back_to_pytesseract(monkeypatch):
    monkeypatch.setitem(sys.modules, "rapidocr", None)  # ImportError on use
    monkeypatch.setattr(vision, "_engine", None)
    fake = types.SimpleNamespace(
        image_to_string=lambda im, lang="eng": "read text")
    monkeypatch.setitem(sys.modules, "pytesseract", fake)
    from PIL import Image
    out = vision.ocr(Image.new("RGB", (8, 8)))
    assert out["text"] == "read text" and out["value"] == "read text"


def test_ocr_real_rapidocr():
    pytest.importorskip("rapidocr")
    pytest.importorskip("onnxruntime")
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (520, 140), "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=48)
    except TypeError:
        pytest.skip("Pillow without sized default font")
    draw.text((20, 40), "Invoice 42", fill="black", font=font)
    out = vision.ocr(img)
    assert "invoice" in out["text"].lower()


def test_remove_background_real_snipbg():
    pytest.importorskip("snipbg")
    pytest.importorskip("onnxruntime")
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (200, 200), "white")
    ImageDraw.Draw(img).ellipse([50, 50, 150, 150], fill=(200, 40, 40))
    out = vision.remove_background(img)
    cut = Image.open(__import__("io").BytesIO(out["imageData"])).convert("RGBA")
    assert cut.getpixel((2, 2))[3] == 0      # corner: background removed
    assert cut.getpixel((100, 100))[3] == 255  # centre: subject kept


def test_vision_missing_backend_names_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "snipbg", None)
    monkeypatch.setitem(sys.modules, "rembg", None)
    from PIL import Image
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[vision\]"):
        vision.remove_background(Image.new("RGB", (8, 8)))
    monkeypatch.setitem(sys.modules, "rapidocr", None)
    monkeypatch.setitem(sys.modules, "pytesseract", None)
    monkeypatch.setattr(vision, "_engine", None)
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[vision\]"):
        vision.ocr(Image.new("RGB", (8, 8)))


# ── pdf ─────────────────────────────────────────────────────────────────────

def test_pdf_missing_backend_names_extra():
    if importlib.util.find_spec("weasyprint") is not None:
        pytest.skip("weasyprint installed; named-error path not applicable")
    with pytest.raises(CircuitFlowError, match=r"circuitflow\[docs\]"):
        pdf.render("<p>hi</p>")


# ── tovec ───────────────────────────────────────────────────────────────────

def test_tovec_real_vtracer():
    vtracer = pytest.importorskip("vtracer")
    PIL = pytest.importorskip("PIL")
    im = PIL.Image.new("RGB", (40, 40), (255, 255, 255))
    from PIL import ImageDraw
    ImageDraw.Draw(im).rectangle([5, 5, 30, 30], fill=(200, 30, 30))
    out = tovec.to_svg(im)
    assert "<svg" in out["svg"]
    assert out["value"] == out["svg"]
