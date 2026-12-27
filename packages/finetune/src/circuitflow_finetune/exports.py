"""Export a tuned bundle to measured variants: GGUF (llama.cpp) and MLX.

Both start from merged HF weights (created from the adapter when missing).
llama.cpp tools are resolved from PATH, ``LLAMA_CPP_DIR`` or an explicit
``llama_dir``; the HF->GGUF converter script is fetched from llama.cpp when
auto-install is enabled. No machine-specific paths are stored here.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, List, Optional, Sequence

from .installer import InstallError, _default_log, auto_install_enabled, pip_install
from .variants import Variant

GGUF_QUANTS = ("q4_k_m", "q4_k_s", "q4_0", "q5_k_m", "q5_k_s", "q8_0")
_ALIASES = {"q4": "q4_k_m", "q5": "q5_k_m", "q8": "q8_0"}
_BITS = {"q4_k_m": 4, "q4_k_s": 4, "q4_0": 4, "q5_k_m": 5, "q5_k_s": 5, "q8_0": 8}
_CONVERTER_ARCHIVE = "https://github.com/ggml-org/llama.cpp/archive/refs/%s.tar.gz"


class ExportError(RuntimeError):
    """An export tool is missing or a conversion/quantisation step failed."""


@dataclass
class LlamaTools:
    quantize: str
    converter: str
    server: Optional[str] = None
    version: str = "llama.cpp"


def _cache_dir() -> Path:
    root = os.environ.get("CIRCUITFLOW_CACHE") or os.environ.get("XDG_CACHE_HOME")
    directory = (Path(root) if root else Path.home() / ".cache") / "circuitflow-finetune"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _locate(names: Sequence[str], directory: Optional[Path]) -> Optional[str]:
    candidates: List[Path] = []
    if directory is not None:
        for name in names:
            candidates += [directory / name, directory / "build" / "bin" / name]
    for name in names:
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def _converter(auto: Optional[bool], log: Callable[[str], None]) -> Optional[str]:
    """A llama.cpp source checkout is needed: the converter imports sibling modules."""
    cache = _cache_dir()
    src_dir = cache / "llama.cpp-src"
    target = src_dir / "convert_hf_to_gguf.py"
    if target.is_file() and target.stat().st_size > 1000:
        return str(target)
    enabled = auto_install_enabled() if auto is None else bool(auto)
    if not enabled:
        return None
    tag = os.environ.get("CIRCUITFLOW_LLAMA_TAG", "master")
    ref = "heads/" + tag if tag == "master" else "tags/" + tag
    url = _CONVERTER_ARCHIVE % ref
    log("downloading llama.cpp source (%s)" % tag)
    try:
        import io
        import tarfile

        data = urllib.request.urlopen(url, timeout=120).read()
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            for member in tar.getmembers():
                parts = Path(member.name).parts
                if len(parts) >= 2 and member.isfile() and (
                    parts[1] == "convert_hf_to_gguf.py" or parts[1] == "conversion.py"
                    or parts[1] in ("conversion", "gguf-py")
                ):
                    member.name = str(Path(*parts[1:]))
                    tar.extract(member, str(src_dir))
    except Exception as exc:  # noqa: BLE001
        raise ExportError("could not fetch %s: %s (set LLAMA_CPP_DIR to a llama.cpp checkout)" % (url, exc)) from exc
    if not target.is_file():
        raise ExportError("downloaded llama.cpp source but convert_hf_to_gguf.py was not found")
    return str(target)


def find_llama_tools(
    llama_dir: Optional[Any] = None,
    *,
    auto_install: Optional[bool] = None,
    log: Optional[Callable[[str], None]] = None,
) -> LlamaTools:
    """Locate llama-quantize, llama-server and the HF->GGUF converter."""
    log = log or _default_log
    enabled = auto_install_enabled() if auto_install is None else bool(auto_install)
    raw = llama_dir or os.environ.get("CIRCUITFLOW_LLAMA_CPP_DIR") or os.environ.get("LLAMA_CPP_DIR")
    directory = Path(raw) if raw else None
    quantize = _locate(("llama-quantize", "llama-quantize.exe"), directory)
    server = _locate(("llama-server", "llama-server.exe"), directory)
    if quantize is None and enabled and sys.platform == "darwin" and shutil.which("brew"):
        log("installing llama.cpp with Homebrew")
        if subprocess.run(["brew", "install", "llama.cpp"], capture_output=True, text=True).returncode == 0:
            quantize = _locate(("llama-quantize", "llama-quantize.exe"), directory)
            server = server or _locate(("llama-server", "llama-server.exe"), directory)
    if quantize is None:
        raise ExportError(
            "llama-quantize not found: install llama.cpp (e.g. brew install llama.cpp), put it on PATH, "
            "or pass llama_dir=/path/to/llama.cpp/build/bin"
        )
    converter = None
    if directory is not None:
        for folder in (directory, directory.parent):
            for name in ("convert_hf_to_gguf.py", "convert-hf-to-gguf.py"):
                if (folder / name).is_file():
                    converter = str(folder / name)
                    break
            if converter:
                break
    env_converter = os.environ.get("CIRCUITFLOW_HF2GGUF")
    if converter is None and env_converter and Path(env_converter).is_file():
        converter = env_converter
    if converter is None:
        converter = _converter(auto_install, log)
    if converter is None:
        raise ExportError(
            "convert_hf_to_gguf.py not found: pass llama_dir to a llama.cpp checkout or enable auto-install "
            "(downloads the converter and installs gguf)"
        )
    if enabled:
        missing = [name for name in ("gguf", "sentencepiece") if importlib.util.find_spec(name) is None]
        if missing:
            log("installing " + " ".join(missing))
            try:
                pip_install(missing, log=log)
            except InstallError as exc:
                raise ExportError(str(exc)) from exc
    version = "llama.cpp@" + directory.name if directory is not None else "llama.cpp"
    return LlamaTools(quantize=quantize, converter=converter, server=server, version=version)


def _merged(bundle: Path, source: Optional[Any], log: Callable[[str], None]) -> Path:
    if source is not None:
        merged = Path(source)
        if not merged.exists():
            raise ExportError("merged model not found: %s" % merged)
        return merged
    merged = bundle / "outputs" / "merged"
    if not (merged / "config.json").exists():
        from .deploy import merge_adapter

        log("merging adapter into standalone weights first")
        merge_adapter(bundle, out_dir=merged)
    return merged


def _run(command: Sequence[str], *, cwd: Optional[Path] = None, env: Optional[dict] = None) -> None:
    result = subprocess.run([str(c) for c in command], capture_output=True, text=True,
                            cwd=str(cwd) if cwd else None, env=env)
    if result.returncode != 0:
        raise ExportError("command failed (%d): %s\n%s" % (
            result.returncode, " ".join(str(c) for c in command[:4]), (result.stdout + result.stderr)[-1000:]))


def export_gguf(
    bundle_dir: Any,
    quant: str = "q4_k_m",
    *,
    out_dir: Optional[Any] = None,
    source: Optional[Any] = None,
    llama_dir: Optional[Any] = None,
    auto_install: Optional[bool] = None,
    log: Optional[Callable[[str], None]] = None,
) -> Variant:
    """Convert + quantise a tuned bundle to a GGUF variant via llama.cpp."""
    log = log or _default_log
    key = str(quant).lower()
    key = key.split(":", 1)[1] if key.startswith("gguf:") else key
    key = _ALIASES.get(key, key)
    if key not in GGUF_QUANTS:
        raise ValueError("unknown GGUF quant %r (choose from %s)" % (quant, ", ".join(GGUF_QUANTS)))
    bundle = Path(bundle_dir)
    merged = _merged(bundle, source, log)
    tools = find_llama_tools(llama_dir, auto_install=auto_install, log=log)
    work = bundle / "outputs" / "gguf"
    work.mkdir(parents=True, exist_ok=True)
    f16 = work / "model-f16.gguf"
    if not (f16.exists() and f16.stat().st_size > 0):
        log("converting merged weights to GGUF f16")
        conv_dir = Path(tools.converter).parent
        env = dict(os.environ)
        extra = [str(conv_dir / sub) for sub in ("gguf-py", "gguf-py/src") if (conv_dir / sub).is_dir()]
        if extra:
            env["PYTHONPATH"] = os.pathsep.join(extra + [env.get("PYTHONPATH", "")]).strip(os.pathsep)
        _run([sys.executable, tools.converter, str(merged), "--outfile", str(f16), "--outtype", "f16"],
             cwd=conv_dir, env=env)
    if not (f16.exists() and f16.stat().st_size > 0):
        raise ExportError("converter finished but %s was not created" % f16)
    target_dir = Path(out_dir) if out_dir is not None else (bundle / "outputs" / "variants" / key)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / ("model-%s.gguf" % key)
    log("quantizing to %s" % key)
    _run([tools.quantize, str(f16), str(target), key.upper()])
    if not (target.exists() and target.stat().st_size > 0):
        raise ExportError("llama-quantize finished but %s was not created" % target)
    return Variant(
        id=key, format="gguf", path=str(target), bits=_BITS.get(key), group_size=32,
        size_bytes=target.stat().st_size, tool=tools.version,
        devices=["cpu", "metal", "cuda", "wasm"], runtimes=["llamacpp", "ollama", "wasm"],
    )


def export_mlx(
    bundle_dir: Any,
    bits: int = 4,
    *,
    out_dir: Optional[Any] = None,
    source: Optional[Any] = None,
    auto_install: Optional[bool] = None,
    log: Optional[Callable[[str], None]] = None,
) -> Variant:
    """Quantise a tuned bundle to an MLX model directory (Apple Silicon)."""
    log = log or _default_log
    if sys.platform != "darwin":
        raise ExportError("MLX export needs Apple Silicon (macOS)")
    bits = int(bits)
    if bits not in (4, 6, 8):
        raise ValueError("MLX export bits must be 4, 6 or 8")
    enabled = auto_install_enabled() if auto_install is None else bool(auto_install)
    if importlib.util.find_spec("mlx_lm") is None:
        if not enabled:
            raise ExportError("mlx_lm is required for MLX export: pip install mlx-lm")
        log("installing mlx-lm")
        pip_install(["mlx-lm"], log=log)
    exe = shutil.which("mlx_lm.convert") or str(Path(sys.executable).parent / "mlx_lm.convert")
    if not Path(exe).exists():
        raise ExportError("mlx_lm.convert not found: pip install mlx-lm")
    bundle = Path(bundle_dir)
    merged = _merged(bundle, source, log)
    target = Path(out_dir) if out_dir is not None else (bundle / "outputs" / "variants" / ("mlx-%dbit" % bits))
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        shutil.rmtree(target)  # mlx_lm.convert refuses an existing target
    log("converting to MLX %d-bit" % bits)
    _run([exe, "--hf-path", str(merged), "--mlx-path", str(target), "-q", "--q-bits", str(bits)])
    if not target.is_dir() or not any(target.iterdir()):
        raise ExportError("mlx_lm.convert produced no files in %s" % target)
    size = sum(p.stat().st_size for p in target.rglob("*") if p.is_file())
    return Variant(
        id="mlx-%dbit" % bits, format="mlx", path=str(target), bits=bits, group_size=64,
        size_bytes=size, tool="mlx_lm", devices=["mlx"], runtimes=["mlx"],
    )


def export_variant(
    bundle_dir: Any,
    spec: str,
    *,
    out_dir: Optional[Any] = None,
    source: Optional[Any] = None,
    llama_dir: Optional[Any] = None,
    auto_install: Optional[bool] = None,
    log: Optional[Callable[[str], None]] = None,
) -> Variant:
    """Dispatch a spec: ``gguf:q4_k_m``, ``q4_k_m``, ``mlx:4bit``, ``mlx-8bit``."""
    lowered = str(spec).lower()
    if lowered.startswith("mlx"):
        name = lowered.split(":", 1)[1] if ":" in lowered else lowered
        digits = "".join(ch for ch in name if ch.isdigit())
        return export_mlx(bundle_dir, int(digits or 4), out_dir=out_dir, source=source,
                          auto_install=auto_install, log=log)
    return export_gguf(bundle_dir, lowered, out_dir=out_dir, source=source, llama_dir=llama_dir,
                       auto_install=auto_install, log=log)

