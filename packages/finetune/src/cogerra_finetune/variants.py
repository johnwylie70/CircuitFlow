"""Deployment variants: quants of one tuned model, each measured.

A variant is a concrete export of a trained model (merged bf16, GGUF q4_k_m,
MLX 4-bit, ...) with size, compatible devices/runtimes and its own held-out
scorecard. ``select_variant`` picks the cheapest variant that keeps quality
within a tolerance of the best measured one.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

# bytes per parameter, rough (weights only; KV cache/context come on top)
BYTES_PER_PARAM: Dict[str, float] = {
    "bf16": 2.0, "fp16": 2.0, "safetensors": 2.0, "merged": 2.0, "f16": 2.0,
    "q8_0": 1.06, "q8": 1.06, "int8": 1.05,
    "q5_k_m": 0.75, "q5": 0.75, "q4_k_m": 0.61, "q4_k_s": 0.59, "q4_0": 0.56,
    "q4": 0.58, "4bit": 0.58, "awq": 0.58, "gptq": 0.58,
}

DEVICES: Dict[str, List[str]] = {
    "peft": ["cuda", "rocm", "cpu", "mlx"],
    "merged": ["cuda", "rocm", "cpu", "mlx"],
    "safetensors": ["cuda", "rocm", "cpu", "mlx"],
    "gguf": ["cpu", "metal", "cuda", "wasm"],
    "mlx": ["mlx"],
    "awq": ["cuda"],
    "gptq": ["cuda"],
}

RUNTIMES: Dict[str, List[str]] = {
    "peft": ["transformers", "vllm"],
    "merged": ["transformers", "vllm"],
    "safetensors": ["transformers", "vllm"],
    "gguf": ["llamacpp", "ollama", "wasm", "vllm"],
    "mlx": ["mlx"],
    "awq": ["vllm"],
    "gptq": ["vllm"],
}


@dataclass
class Variant:
    id: str
    format: str
    path: Optional[str] = None
    bits: Optional[int] = None
    group_size: Optional[int] = None
    size_bytes: Optional[int] = None
    devices: List[str] = field(default_factory=list)
    runtimes: List[str] = field(default_factory=list)
    tool: Optional[str] = None
    calibration: Optional[str] = None
    scorecard: Optional[Dict[str, Any]] = None

    def __post_init__(self) -> None:
        if not self.devices:
            self.devices = list(DEVICES.get(self.format, []))
        if not self.runtimes:
            self.runtimes = list(RUNTIMES.get(self.format, []))

    @property
    def size_gb(self) -> float:
        return round((self.size_bytes or 0) / (1024 ** 3), 2)

    @property
    def held_out(self) -> Optional[float]:
        if not self.scorecard:
            return None
        value = self.scorecard.get("tuned", self.scorecard)
        if isinstance(value, Mapping):
            rate = value.get("pass_rate")
            return float(rate) if rate is not None else None
        return None

    def as_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "id": self.id,
            "format": self.format,
            "path": self.path,
            "bits": self.bits,
            "group_size": self.group_size,
            "size_bytes": self.size_bytes,
            "size_gb": self.size_gb,
            "devices": list(self.devices),
            "runtimes": list(self.runtimes),
            "tool": self.tool,
            "calibration": self.calibration,
        }
        if self.scorecard is not None:
            data["scorecard"] = self.scorecard
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Variant":
        known = {
            "id", "format", "path", "bits", "group_size", "size_bytes",
            "devices", "runtimes", "tool", "calibration", "scorecard",
        }
        return cls(
            id=str(data["id"]),
            format=str(data.get("format") or ""),
            path=data.get("path"),
            bits=data.get("bits"),
            group_size=data.get("group_size"),
            size_bytes=data.get("size_bytes"),
            devices=list(data.get("devices") or []),
            runtimes=list(data.get("runtimes") or []),
            tool=data.get("tool"),
            calibration=data.get("calibration"),
            scorecard=dict(data["scorecard"]) if data.get("scorecard") else None,
            **{k: data[k] for k in ()},
        )


def estimate_size_bytes(params_b: float, quant: str) -> int:
    """Rough weight size in bytes for params_b billion params at a quant."""
    key = quant.lower()
    if key not in BYTES_PER_PARAM:
        for candidate in BYTES_PER_PARAM:
            if key.startswith(candidate):
                key = candidate
                break
    per_param = BYTES_PER_PARAM.get(key)
    if per_param is None:
        raise ValueError("unknown quant %r for a size estimate" % quant)
    return int(params_b * 1e9 * per_param)


def parse_quant_spec(spec: str) -> Tuple[str, str]:
    """'gguf:q4_k_m' -> ('gguf', 'q4_k_m'); bare ids pass through."""
    if ":" in spec:
        fmt, name = spec.split(":", 1)
        return fmt.strip().lower(), name.strip()
    return "", spec.strip()


def _score_delta(rate: float, best: float) -> float:
    return round(rate - best, 4)


def select_variant(
    variants: Sequence[Mapping[str, Any]],
    *,
    quant: str = "auto",
    runtime: Optional[str] = None,
    devices: Optional[Sequence[str]] = None,
    memory_gb: Optional[float] = None,
    tolerance: float = 0.02,
    params_b: Optional[float] = None,
) -> Dict[str, Any]:
    """Pick a variant for a target.

    ``quant='auto'`` prefers the smallest measured variant whose held-out score
    is within ``tolerance`` of the best measured one. Explicit ``quant`` (a
    variant id or ``format:id``) selects that variant if compatible. Returns
    ``{variant: <dict>, reason: str, verified: bool, quality_drop: float|None}``.
    """
    items = [dict(v) for v in variants]
    if not items:
        raise ValueError("no deployment variants available — export one first")

    def compatible(item: Mapping[str, Any]) -> bool:
        if runtime and item.get("runtimes") and runtime not in item["runtimes"]:
            return False
        if devices and item.get("devices") and not set(devices) & set(item["devices"]):
            return False
        if memory_gb and item.get("size_bytes"):
            if float(item["size_bytes"]) > float(memory_gb) * (1024 ** 3) * 0.85:
                return False
        return True

    def with_scores() -> List[Tuple[Mapping[str, Any], float]]:
        scored = []
        for item in items:
            card = item.get("scorecard") or {}
            tuned = card.get("tuned", card) if isinstance(card, Mapping) else {}
            if isinstance(tuned, Mapping) and tuned.get("pass_rate") is not None and int(tuned.get("n", 1)) > 0:
                scored.append((item, float(tuned["pass_rate"])))
        return scored

    if quant and quant != "auto":
        fmt, name = parse_quant_spec(quant)
        wanted = name or quant
        matches = [
            item for item in items
            if item.get("id") == wanted or (fmt and item.get("format") == fmt and item.get("id") == wanted)
            or (fmt and item.get("format") == fmt and item.get("id", "").endswith(wanted))
        ]
        if not matches:
            raise ValueError("no variant %r (available: %s)" % (quant, ", ".join(str(i.get("id")) for i in items)))
        pick = next((m for m in matches if compatible(m)), matches[0])
        scores = with_scores()
        verified = bool(pick.get("scorecard"))
        drop = None
        if scores:
            best = max(rate for _, rate in scores)
            rate = next((r for i, r in scores if i.get("id") == pick.get("id")), None)
            drop = None if rate is None else round(rate - best, 4)
        return {
            "variant": pick,
            "reason": "requested quant %r" % quant,
            "verified": verified,
            "quality_drop": drop,
        }

    scored = [(item, rate) for item, rate in with_scores() if compatible(item)]
    unscored = [item for item in items if compatible(item) and item.get("scorecard") is None]
    if scored:
        best = max(rate for _, rate in scored)
        near = [(item, rate) for item, rate in scored if rate + 1e-9 >= best - tolerance]
        near.sort(key=lambda pair: ((pair[0].get("size_bytes") or 10 ** 18), -pair[1]))
        pick, rate = near[0]
        drop = round(rate - best, 4)
        reason = (
            "smallest of %d measured variant(s) within %.2f of best held-out %.2f (%s -> %.2f)"
            % (len(near), tolerance, best, pick.get("id"), rate)
        )
        return {"variant": pick, "reason": reason, "verified": True, "quality_drop": drop}

    if unscored:
        unscored.sort(key=lambda item: (item.get("size_bytes") or 10 ** 18))
        pick = unscored[0]
        return {
            "variant": pick,
            "reason": "no measured variant fits this target; chose smallest compatible %r (NOT evaluated — run evaluate_variants)" % pick.get("id"),
            "verified": False,
            "quality_drop": None,
        }
    raise ValueError(
        "no deployment variant fits target (runtime=%s devices=%s memory_gb=%s); exported: %s"
        % (runtime, devices, memory_gb, ", ".join(str(i.get("id")) for i in items))
    )


# ------------------------------------------------------------------- manifest


def update_manifest_variant(
    manifest_path: Any,
    variant: Mapping[str, Any],
    *,
    selected: bool = False,
) -> Dict[str, Any]:
    """Insert/replace a variant in ``manifest.json``'s ``variants`` list."""
    path = Path(manifest_path)
    manifest: Dict[str, Any] = {}
    if path.exists():
        manifest = json.loads(path.read_text(encoding="utf-8"))
    variants: List[Dict[str, Any]] = list(manifest.get("variants") or [])
    incoming = dict(variant)
    replaced = False
    for index, existing in enumerate(variants):
        if existing.get("id") == incoming.get("id"):
            variants[index] = incoming
            replaced = True
            break
    if not replaced:
        variants.append(incoming)
    manifest["variants"] = variants
    if selected:
        manifest["quant"] = incoming.get("id")
        manifest["selected_variant"] = incoming
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest


def variant_table(variants: Sequence[Mapping[str, Any]], *, best: Optional[float] = None) -> str:
    """A small human-readable comparison table for the CLI/docs."""
    if best is None:
        rates = [Variant.from_dict(v).held_out for v in variants]
        rates = [r for r in rates if r is not None]
        best = max(rates) if rates else None
    lines = ["variant        format   size GB  devices                          held-out"]
    for v in variants:
        item = Variant.from_dict(v)
        held = "—" if item.held_out is None else "%.2f%s" % (
            item.held_out,
            (" (%+.2f)" % (item.held_out - best)) if best is not None and item.held_out != best else "",
        )
        lines.append("%-14s %-8s %7.2f  %-32s %s" % (
            item.id, item.format, item.size_gb, ",".join(item.devices), held,
        ))
    return "\n".join(lines)
