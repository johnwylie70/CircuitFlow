"""Tests for quant variants, exports, selection and deploy integration."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from circuitflow_finetune import (
    ExportError,
    Variant,
    estimate_size_bytes,
    export_gguf,
    export_mlx,
    find_llama_tools,
    parse_quant_spec,
    select_variant,
    update_manifest_variant,
    variant_table,
)
from circuitflow_finetune import exports as exports_mod


def v(vid, fmt, size_mb, score=None, devices=None, runtimes=None):
    base = {"id": vid, "format": fmt, "path": "/tmp/" + vid, "size_bytes": size_mb * 1024 * 1024}
    if score is not None:
        base["scorecard"] = {"tuned": {"n": 20, "pass_rate": score}}
    if devices:
        base["devices"] = devices
    if runtimes:
        base["runtimes"] = runtimes
    return base


# ------------------------------------------------------------- variant model


def test_variant_roundtrip_and_helpers():
    item = Variant(id="q4_k_m", format="gguf", path="/m.gguf", bits=4, size_bytes=1024 ** 3,
                   scorecard={"tuned": {"n": 10, "pass_rate": 0.9}})
    assert item.size_gb == 1.0 and item.held_out == 0.9
    back = Variant.from_dict(item.as_dict())
    assert back.id == "q4_k_m" and back.devices == ["cpu", "metal", "cuda", "wasm"]
    assert "llamacpp" in back.runtimes and back.held_out == 0.9
    assert parse_quant_spec("gguf:q4_k_m") == ("gguf", "q4_k_m")
    assert parse_quant_spec("mlx:4bit") == ("mlx", "4bit")
    assert estimate_size_bytes(4.0, "bf16") == 8_000_000_000
    assert estimate_size_bytes(4.0, "q4_k_m") < estimate_size_bytes(4.0, "q8_0")
    with pytest.raises(ValueError):
        estimate_size_bytes(1.0, "mystery")


def test_select_variant_auto_prefers_smallest_within_tolerance():
    variants = [
        v("bf16", "merged", 8000, 1.00, runtimes=["transformers", "vllm"]),
        v("q4_k_m", "gguf", 2600, 0.99, runtimes=["llamacpp", "ollama", "wasm"]),
        v("q8_0", "gguf", 4300, 1.00, runtimes=["llamacpp", "ollama", "wasm"]),
    ]
    choice = select_variant(variants, tolerance=0.02)
    assert choice["variant"]["id"] == "q4_k_m" and choice["verified"] is True
    assert choice["quality_drop"] == pytest.approx(-0.01)
    # explicit quant
    assert select_variant(variants, quant="q8_0")["variant"]["id"] == "q8_0"
    assert select_variant(variants, quant="gguf:q4_k_m")["variant"]["id"] == "q4_k_m"
    # runtime filter
    only_llama = [x for x in variants if x["id"] != "bf16"]
    assert select_variant(only_llama, runtime="llamacpp")["variant"]["id"] == "q4_k_m"
    # strict tolerance picks the 1.00 variant (q8 is smaller than bf16 but larger than q4)
    strict = select_variant(only_llama, tolerance=0.0)
    assert strict["variant"]["id"] == "q8_0"
    with pytest.raises(ValueError, match="no variant"):
        select_variant(variants, quant="awq:4bit")
    with pytest.raises(ValueError, match="no deployment variant fits"):
        select_variant(variants, runtime="mlx")


def test_select_variant_unscored_is_marked_unverified_and_memory_filters():
    variants = [v("q8_0", "gguf", 4300), v("q4_k_m", "gguf", 2600)]
    choice = select_variant(variants, runtime="llamacpp")
    assert choice["variant"]["id"] == "q4_k_m" and choice["verified"] is False
    # memory 2.6 GB can't hold q4 (0.85 headroom) -> no fit
    with pytest.raises(ValueError, match="no deployment variant fits"):
        select_variant(variants, runtime="llamacpp", memory_gb=2.0)


def test_manifest_update_and_table(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"name": "m", "variants": []}))
    update_manifest_variant(manifest, v("q4_k_m", "gguf", 2600, 0.98))
    update_manifest_variant(manifest, v("q8_0", "gguf", 4300, 1.0), selected=True)
    data = json.loads(manifest.read_text())
    assert [x["id"] for x in data["variants"]] == ["q4_k_m", "q8_0"]
    assert data["quant"] == "q8_0" and data["selected_variant"]["id"] == "q8_0"
    table = variant_table(data["variants"])
    assert "q4_k_m" in table and "(-0.02)" in table and "q8_0" in table


# ------------------------------------------------------------------- exports


def _fake_run(cmd, **kwargs):
    """Turn `<tool> ... --outfile X` / `<quantize> in out TYPE` into fake outputs."""
    args = [str(c) for c in cmd]
    if "--outfile" in args:
        Path(args[args.index("--outfile") + 1]).write_bytes(b"GGUF-f16")
    elif args and args[0].endswith("llama-quantize"):
        Path(args[2]).write_bytes(b"GGUF" + args[3].encode())
    elif args and args[0].endswith("mlx_lm.convert"):
        out = Path(args[args.index("--mlx-path") + 1])
        out.mkdir(parents=True, exist_ok=True)
        (out / "model.safetensors").write_bytes(b"mlx")
    return None


def test_find_llama_tools_and_export_gguf(tmp_path, monkeypatch):
    tools_dir = tmp_path / "llama.cpp"
    tools_dir.mkdir()
    for name in ("llama-quantize", "llama-server", "convert_hf_to_gguf.py"):
        (tools_dir / name).write_text("#!/bin/sh\n")
    merged = tmp_path / "merged"
    merged.mkdir()
    (merged / "config.json").write_text("{}")
    bundle = tmp_path / "bundle"
    (bundle / "outputs").mkdir(parents=True)

    seen = []

    def fake_run(cmd, **kwargs):
        seen.append([str(c) for c in cmd])
        _fake_run(cmd, **kwargs)

    monkeypatch.setattr(exports_mod, "_run", fake_run)
    monkeypatch.setattr(exports_mod.shutil, "which", lambda name: None)
    tools = find_llama_tools(tools_dir, auto_install=False)
    assert tools.quantize.endswith("llama-quantize") and tools.server.endswith("llama-server")
    assert tools.converter.endswith("convert_hf_to_gguf.py")
    variant = export_gguf(bundle, "gguf:q4", source=merged, llama_dir=tools_dir, auto_install=False)
    assert variant.id == "q4_k_m" and variant.format == "gguf" and variant.bits == 4
    assert Path(variant.path).exists() and variant.size_bytes == Path(variant.path).stat().st_size
    assert "llama-quantize" in Path(str(seen[1][0])).name and seen[1][-1] == "Q4_K_M"
    assert variant.tool.startswith("llama.cpp@")
    with pytest.raises(ValueError, match="unknown GGUF quant"):
        export_gguf(bundle, "q9", source=merged, llama_dir=tools_dir)


def test_find_llama_tools_missing_gives_hint(tmp_path, monkeypatch):
    monkeypatch.setattr(exports_mod.shutil, "which", lambda name: None)
    monkeypatch.delenv("LLAMA_CPP_DIR", raising=False)
    monkeypatch.delenv("CIRCUITFLOW_LLAMA_CPP_DIR", raising=False)
    with pytest.raises(ExportError, match="llama-quantize not found"):
        find_llama_tools(auto_install=False)


def test_export_mlx_command_and_variant(tmp_path, monkeypatch):
    exe = tmp_path / "mlx_lm.convert"
    exe.write_text("#!/bin/sh\n")
    merged = tmp_path / "merged"
    merged.mkdir()
    (merged / "config.json").write_text("{}")
    bundle = tmp_path / "bundle"
    (bundle / "outputs").mkdir(parents=True)
    seen = []

    def fake_run(cmd, **kwargs):
        seen.append([str(c) for c in cmd])
        _fake_run(cmd, **kwargs)

    monkeypatch.setattr(exports_mod, "_run", fake_run)
    monkeypatch.setattr(exports_mod.shutil, "which", lambda name: str(exe) if name == "mlx_lm.convert" else None)
    monkeypatch.setattr(exports_mod.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(exports_mod.sys, "platform", "darwin")
    variant = export_mlx(bundle, 4, source=merged, auto_install=False)
    assert variant.id == "mlx-4bit" and variant.format == "mlx" and variant.bits == 4
    assert Path(variant.path).is_dir() and (Path(variant.path) / "model.safetensors").exists()
    assert variant.devices == ["mlx"] and variant.runtimes == ["mlx"]
    assert "--q-bits" in seen[0] and seen[0][seen[0].index("--q-bits") + 1] == "4"


# ----------------------------------------------------------- job integration


def test_job_export_and_evaluate_variant(tmp_path, monkeypatch):
    import circuitflow_finetune.job as job_mod
    from circuitflow_finetune import FineTuneJob, fine_tune
    from circuitflow_finetune import serving as serving_mod

    csv_path = tmp_path / "cases.csv"
    csv_path.write_text(
        "name,input,expected\n" + "".join("q%d,question %d,label%d\n" % (i, i, i % 2) for i in range(10)),
        encoding="utf-8",
    )
    job = fine_tune("routing", csv_path, kind="evals", out=tmp_path / "bundle", holdout=0.2)
    job.build()
    job = FineTuneJob.from_bundle(tmp_path / "bundle")

    fake_variant = Variant(id="q4_k_m", format="gguf", path=str(tmp_path / "bundle" / "outputs" / "variants" / "q4_k_m" / "model-q4_k_m.gguf"),
                           bits=4, size_bytes=123456)
    Path(fake_variant.path).parent.mkdir(parents=True)
    Path(fake_variant.path).write_bytes(b"GGUF")
    monkeypatch.setattr("circuitflow_finetune.exports.export_variant", lambda *a, **k: fake_variant)
    exported = job.export_quant("gguf:q4_k_m")
    manifest = json.loads((tmp_path / "bundle" / "outputs" / "manifest.json").read_text())
    assert manifest["variants"][0]["id"] == "q4_k_m"

    class FakeServer:
        def __init__(self, path, *, runtime="auto", **kw):
            self.path, self.runtime, self.base_url, self.model = path, runtime, "http://fake/v1", "m"
        def start(self):
            return self
        def stop(self):
            pass

    monkeypatch.setattr(serving_mod, "ModelServer", FakeServer)
    monkeypatch.setattr("circuitflow_finetune.eval.http_predictor",
                        lambda base_url, model, **kw: (lambda record: record["target"]))
    results = job.evaluate_variants()
    assert results[0]["scorecard"]["tuned"]["pass_rate"] == 1.0
    saved = json.loads((tmp_path / "bundle" / "outputs" / "manifest.json").read_text())
    assert saved["variants"][0]["scorecard"]["tuned"]["pass_rate"] == 1.0


def test_deploy_selects_measured_variant(tmp_path):
    from circuitflow_finetune import package_artifacts

    bundle = tmp_path / "bundle"
    (bundle / "outputs" / "adapter").mkdir(parents=True)
    (bundle / "outputs" / "adapter" / "adapter_config.json").write_text("{}")
    (bundle / "job.json").write_text(json.dumps({"base": "Qwen/Qwen3-4B"}))
    variants_dir = bundle / "outputs" / "variants"
    for vid, size, score in (("q4_k_m", 2600, 0.99), ("q8_0", 4300, 1.0)):
        folder = variants_dir / vid
        folder.mkdir(parents=True)
        (folder / ("model-%s.gguf" % vid)).write_bytes(b"GGUF")
    manifest = {"name": "t", "base": {"id": "Qwen/Qwen3-4B"}, "variants": [
        {"id": "q4_k_m", "format": "gguf", "path": str(variants_dir / "q4_k_m" / "model-q4_k_m.gguf"),
         "size_bytes": 2600 * 1024 * 1024, "scorecard": {"tuned": {"n": 10, "pass_rate": 0.99}}},
        {"id": "q8_0", "format": "gguf", "path": str(variants_dir / "q8_0" / "model-q8_0.gguf"),
         "size_bytes": 4300 * 1024 * 1024, "scorecard": {"tuned": {"n": 10, "pass_rate": 1.0}}},
    ]}
    (bundle / "outputs" / "manifest.json").write_text(json.dumps(manifest))
    result = package_artifacts(bundle, "t", "llamacpp", out_dir=tmp_path / "out")
    model_dir = tmp_path / "out" / "models" / "t"
    selected = json.loads((model_dir / "manifest.json").read_text())
    assert selected["quant"] == "q4_k_m" and selected["gguf"] == "model-q4_k_m.gguf"
    assert (model_dir / "model-q4_k_m.gguf").exists()
    assert "model-q4_k_m.gguf" in (model_dir / "serve.sh").read_text()
    assert result["entry"]["model_file"] == "model-q4_k_m.gguf"
    # explicit q8 wins
    package_artifacts(bundle, "t", "ollama", out_dir=tmp_path / "out2", quant="q8_0")
    modelfile = (tmp_path / "out2" / "models" / "t" / "Modelfile").read_text()
    assert "FROM ./model-q8_0.gguf" in modelfile


def test_infer_kind_detects_conversations_and_files(tmp_path):
    conv = tmp_path / "threads.jsonl"
    conv.write_text(json.dumps({"messages": [{"role": "user", "content": "hi"}]}) + "\n")
    files = tmp_path / "qa.jsonl"
    files.write_text(json.dumps({"prompt": "hi", "response": "hello"}) + "\n")
    evals = tmp_path / "evals.csv"
    evals.write_text("name,input,expected\nq,hi,hello\n")
    from circuitflow_finetune.job import _infer_kind

    assert _infer_kind(conv, None) == "conversations"
    assert _infer_kind(files, None) == "files"
    assert _infer_kind(evals, None) == "evals"
