"""imgops — Pillow ops + OpenCV detect ops (the [images] extra)."""

from __future__ import annotations

import io
import sys

import pytest

pytest.importorskip("PIL")
from PIL import Image, ImageDraw  # noqa: E402

from circuitflow import imgops  # noqa: E402


def _image(size=(120, 80), color=(200, 100, 50)):
    return Image.new("RGB", size, color)


def _reopen(result):
    return Image.open(io.BytesIO(result["imageData"]))


def test_resize_keeps_aspect():
    out = imgops.resize(_image(), width=60)
    assert _reopen(out).size == (60, 40)
    assert out["outputExt"] == "png"


def test_rotate_flip_crop_convert():
    im = _image((40, 20))
    assert _reopen(imgops.rotate(im, 90)).size == (20, 40)
    assert _reopen(imgops.flip(im, horizontal=True)).size == (40, 20)
    assert _reopen(imgops.crop(im, 5, 5, 10, 8)).size == (10, 8)
    jpg = imgops.convert(im, "JPEG")
    assert jpg["outputMimeType"] == "image/jpeg"
    assert _reopen(jpg).format == "JPEG"


def test_strip_metadata_drops_exif():
    im = _image()
    im.info["exif"] = b"secret"
    out = imgops.strip_metadata(im)
    assert b"secret" not in out["imageData"]


def test_watermark_and_layers():
    base = _image((100, 60), (10, 10, 10))
    mark = Image.new("RGBA", (20, 10), (255, 0, 0, 255))
    out = imgops.watermark(base, mark, position=(5, 5))
    assert _reopen(out).size == (100, 60)

    layered = imgops.layers([base, _image((100, 60), (0, 0, 255))])
    assert _reopen(layered).size == (100, 60)


def test_icon_sets_are_named_saveable():
    icons = imgops.favicon_set(_image(), sizes=(16, 32))
    assert [i["name"] for i in icons] == ["favicon-16.png", "favicon-32.png"]
    assert all(i["imageData"] for i in icons)


def test_canny_and_threshold_return_png():
    im = _image()
    draw = ImageDraw.Draw(im)
    draw.rectangle([10, 10, 60, 40], fill=(0, 0, 0))
    edges = imgops.canny(im)
    assert _reopen(edges).mode == "L"
    binary = imgops.threshold(im)
    reopened = _reopen(binary)
    pixels = (reopened.get_flattened_data() if hasattr(reopened, "get_flattened_data")
              else reopened.getdata())
    assert set(pixels) <= {0, 255}


def test_find_contours_and_detect_shapes():
    im = _image((120, 90), (255, 255, 255))
    draw = ImageDraw.Draw(im)
    draw.rectangle([15, 15, 75, 55], fill=(0, 0, 0))
    contours = imgops.find_contours(im)
    assert contours["count"] >= 1
    # RETR_EXTERNAL also returns the image border itself; the drawn
    # rectangle is among the contours.
    assert any(c["bbox"] == [15, 15, 61, 41] for c in contours["value"])

    shapes = imgops.detect_shapes(im)
    assert shapes["count"] >= 1
    assert shapes["value"][0]["shape"] in ("rectangle", "square")


def test_bytes_input(tmp_path):
    path = tmp_path / "in.png"
    _image().save(path)
    out = imgops.resize(path.read_bytes(), height=20)
    assert _reopen(out).size == (30, 20)


def test_detect_ops_fallback_without_cv2(monkeypatch):
    # The iOS bundled runtime: numpy + Pillow present, cv2 absent.
    monkeypatch.setitem(sys.modules, "cv2", None)
    im = _image((120, 90), (255, 255, 255))
    draw = ImageDraw.Draw(im)
    draw.rectangle([15, 15, 75, 55], fill=(0, 0, 0))

    binary = imgops.threshold(im)
    reopened = _reopen(binary)
    pixels = (reopened.get_flattened_data() if hasattr(reopened, "get_flattened_data")
              else reopened.getdata())
    assert set(pixels) <= {0, 255}

    edges = imgops.canny(im)
    edge_img = _reopen(edges)
    assert edge_img.mode == "L"
    edge_pixels = (edge_img.get_flattened_data()
                   if hasattr(edge_img, "get_flattened_data") else edge_img.getdata())
    assert sum(1 for p in edge_pixels if p) > 50

    contours = imgops.find_contours(im)
    assert any(c["bbox"] == [15, 15, 61, 41] for c in contours["value"]), contours
    assert any(len(c["points"]) == 4 for c in contours["value"]), contours

    shapes = imgops.detect_shapes(im)
    assert any(s["shape"] in ("rectangle", "square") for s in shapes["value"]), shapes


def test_detect_fallback_circle(monkeypatch):
    monkeypatch.setitem(sys.modules, "cv2", None)
    im = _image((120, 120), (255, 255, 255))
    ImageDraw.Draw(im).ellipse([20, 20, 100, 100], fill=(0, 0, 0))
    shapes = imgops.detect_shapes(im)
    assert any(s["shape"] == "circle" for s in shapes["value"]), shapes


def test_missing_backend_names_the_extra(monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "PIL", None)
    # PIL import inside imgops is function-local; blocking downstream
    # modules exercised here is enough to prove the named error path.
    with pytest.raises(Exception) as exc:
        imgops.resize(_image(), width=10)
    assert "circuitflow[images]" in str(exc.value)
