"""FineTuneJob: the four-step loop — plan, run, evaluate, deploy."""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Union

from .builders import Dataset, build_dataset
from .catalog import CATALOG, RECIPES, Hardware, BaseModel, detect_hardware, recommend, resolve_base
from .deploy import PACKAGE_TARGETS, package_artifacts
from .eval import EvalScore, Judge, Predictor, ScoreCard, scorecard
from .records import DataCard, read_jsonl, write_jsonl
from .runners import Runner, get_runner
from .variants import Variant, variant_table

DEFAULT_HYPERPARAMS: Dict[str, Any] = {
    "epochs": 2,
    "learning_rate": 0.0002,
    "rank": 16,
    "alpha": 32,
    "batch_size": 1,
    "max_seq_len": 2048,
}

# Rough tokens/second at ~4B params (batch 1) for the plan estimate only;
# scaled by model size. Measured times land in outputs/report.json.
_TOKENS_PER_SEC_AT_4B = {"mlx": 20.0, "cuda": 60.0, "rocm": 45.0, "cpu": 5.0}


def _approx_tokens(records: Sequence[Mapping[str, Any]]) -> int:
    """Rough token count of everything shown to the model (context + target)."""
    chars = 0
    for record in records:
        kind = record.get("kind")
        pieces = []
        if kind == "completion":
            pieces = [str(m.get("content") or "") for m in record.get("context") or []] + [str(record.get("target") or "")]
        elif kind == "conversation":
            pieces = [str(turn.get("content") or "") for turn in record.get("turns") or []]
        elif kind == "text":
            pieces = [str(record.get("text") or "")]
        elif kind == "trace":
            pieces = [json.dumps(m, ensure_ascii=False) for m in record.get("messages") or []]
        elif kind == "preference":
            pieces = [str(m.get("content") or "") for m in record.get("context") or []] + [str(record.get("chosen") or "")]
        chars += sum(len(piece) for piece in pieces) + 24 * max(1, len(pieces))
    return max(1, int(chars / 4))


@dataclass
class Plan:
    name: str
    recipe: str
    base: BaseModel
    hardware: Hardware
    candidates: List[BaseModel]
    target: str
    card: DataCard
    est_minutes: Optional[float] = None
    bundle_dir: str = ""

    def __str__(self) -> str:
        lines = [str(self.card)]
        lines.append("  target:     %s (%s · %s)" % (
            self.target, self.hardware.accelerator,
            ("%s GPU, %.0f GB VRAM" % (self.hardware.gpu_name, self.hardware.vram_gb or 0))
            if self.hardware.gpu_name and self.hardware.vram_gb else
            ("%s GB RAM" % self.hardware.memory_gb if self.hardware.memory_gb else "no GPU detected"),
        ))
        lines.append("  recipe:     %s · base %s (%.1fB params · %s)" % (
            self.recipe, self.base.id, self.base.params_b, self.base.licence))
        if self.candidates:
            lines.append("  candidates: " + " · ".join(
                "%s (q4 ~%.1f GB)" % (m.id.split("/")[-1], m.vram_gb()) for m in self.candidates))
        if self.est_minutes is not None:
            lines.append("  estimate:   ~%s min training (rough, %s)" % (
                ("%d" % round(self.est_minutes)) if self.est_minutes >= 1 else "<1",
                self.hardware.accelerator))
        lines.append("  bundle:     %s" % self.bundle_dir)
        return "\n".join(lines)


def _sha1(path: Path) -> str:
    return hashlib.sha1(path.read_bytes()).hexdigest()


def _infer_kind(data: Any, kind: Optional[str]) -> str:
    if kind:
        return kind
    if isinstance(data, (str, Path)):
        path = Path(data)
        if path.is_dir():
            return "corpus"
        suffix = path.suffix.lower()
        if suffix in (".csv", ".tsv", ".json", ".jsonl", ".ndjson"):
            # Peek at the columns/keys so users rarely need kind= at all.
            try:
                import csv as _csv

                keys: List[str] = []
                if suffix in (".csv", ".tsv"):
                    with path.open("r", encoding="utf-8-sig", newline="") as fh:
                        header = next(_csv.reader(fh, delimiter="\t" if suffix == ".tsv" else ","), [])
                    keys = [h.strip().lower() for h in header]
                else:
                    raw = path.read_text(encoding="utf-8").strip()
                    if suffix == ".json":
                        obj = json.loads(raw)
                        rows = obj if isinstance(obj, list) else next(
                            (obj[k] for k in ("cases", "rows", "data", "examples") if isinstance(obj.get(k), list)), [obj]
                        )
                        first = rows[0] if rows else {}
                    else:
                        first = json.loads(raw.splitlines()[0]) if raw else {}
                    keys = list(first.keys()) if isinstance(first, dict) else []
                    for key in ("messages", "turns"):
                        if key in keys:
                            return "conversations"
                key_set = set(keys)
                if key_set & {"messages", "turns", "transcript"} or (
                    "role" in key_set and ("content" in key_set or "text" in key_set)
                ):
                    return "conversations"
                if key_set & {"prompt", "response", "completion"} and not ({"input", "expected"} & key_set):
                    return "files"
                return "evals"
            except Exception:
                return "evals"
        return "corpus"
    # In-memory rows: look at the first item too.
    try:
        first = data[0] if isinstance(data, (list, tuple)) and data else (next(iter(data)) if isinstance(data, dict) else {})
        if isinstance(first, dict):
            keys = set(first)
            if keys & {"messages", "turns", "transcript"}:
                return "conversations"
            if keys & {"prompt", "response"} and not ({"input", "expected"} & keys):
                return "files"
    except Exception:
        pass
    return "evals"


class FineTuneJob:
    """A fine-tuning run: data + recipe + target, built into a portable bundle."""

    def __init__(
        self,
        name: str,
        data: Any,
        *,
        base: str = "auto",
        recipe: str = "sft",
        eval: Any = None,
        target: str = "auto",
        holdout: float = 0.2,
        val: float = 0.0,
        seed: int = 0,
        system: Optional[str] = None,
        kind: Optional[str] = None,
        prompt: Optional[str] = None,
        response: Optional[str] = None,
        train_on: Optional[Sequence[str]] = None,
        max_chars: int = 1500,
        hyperparams: Optional[Mapping[str, Any]] = None,
        out: Any = None,
    ) -> None:
        if recipe not in RECIPES:
            raise ValueError("unknown recipe %r (choose from %s)" % (recipe, ", ".join(RECIPES)))
        if not name:
            raise ValueError("fine_tune needs a name")
        self.name = str(name)
        self.data = data
        self.base = base or "auto"
        self.recipe = recipe
        self.eval = eval
        self.target = target or "auto"
        self.holdout = holdout
        self.val = val
        self.seed = seed
        self.system = system
        self.kind = kind
        self.prompt = prompt
        self.response = response
        self.train_on = train_on
        self.max_chars = max_chars
        self.hyperparams = {**DEFAULT_HYPERPARAMS, **dict(hyperparams or {})}
        self.bundle_dir = Path(out) if out is not None else (Path(".circuitflow") / "finetune" / self.name)
        self.dataset: Optional[Dataset] = None
        self.job: Optional[Dict[str, Any]] = None
        self.plan_result: Optional[Plan] = None
        self.report: Optional[Dict[str, Any]] = None
        self.scorecard: Optional[ScoreCard] = None
        self.variants: List[Dict[str, Any]] = []
        self.registered: Optional[Dict[str, Any]] = None

    # ------------------------------------------------------------ lifecycle

    def build(self) -> "FineTuneJob":
        """Build records, split train/holdout and write the bundle's data files."""
        kind = _infer_kind(self.data, self.kind)
        dataset = build_dataset(
            self.data,
            kind,
            holdout=self.holdout,
            val=self.val,
            seed=self.seed,
            name=self.name,
            system=self.system,
            prompt=self.prompt,
            response=self.response,
            train_on=self.train_on,
            max_chars=self.max_chars,
        )
        self.dataset = dataset
        bundle = self.bundle_dir
        data_dir = bundle / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        write_jsonl(dataset.records, data_dir / "all.jsonl")
        train = [r for r in dataset.records if r.get("split") != "holdout"]
        holdout = [r for r in dataset.records if r.get("split") == "holdout"]
        write_jsonl(train, data_dir / "train.jsonl")
        write_jsonl(holdout, data_dir / "holdout.jsonl")
        (bundle / "data" / "card.txt").write_text(str(dataset.card) + "\n", encoding="utf-8")

        hardware = detect_hardware()
        base_model = resolve_base(self.base, hardware)
        self.job = {
            "name": self.name,
            "recipe": self.recipe,
            "base": base_model.id,
            "target": self.target,
            "kind": kind,
            "system": self.system,
            "holdout": self.holdout,
            "val": self.val,
            "seed": self.seed,
            "hyperparams": self.hyperparams,
            "eval": str(self.eval) if self.eval else None,
            "counts": {
                "train": len(train),
                "holdout": len(holdout),
                "total": len(dataset.records),
            },
            "train_tokens_estimate": _approx_tokens(train),
            "dataset_sha1": _sha1(data_dir / "all.jsonl"),
            "created_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            "pipeline_version": "1",
        }
        (bundle / "job.json").write_text(json.dumps(self.job, indent=2, ensure_ascii=False), encoding="utf-8")
        return self

    def _ensure_built(self) -> Dict[str, Any]:
        if self.job is None:
            self.build()
        assert self.job is not None
        return self.job

    # ------------------------------------------------------------------ plan

    def plan(self) -> Plan:
        """Print-friendly plan: data read, model candidates, target and rough time."""
        job = self._ensure_built()
        assert self.dataset is not None
        hardware = detect_hardware()
        base_model = resolve_base(job["base"], hardware)
        estimate: Optional[float] = None
        if str(self.target) in ("auto", "local"):
            tokens = max(1, int(job.get("train_tokens_estimate") or self.dataset.card.est_target_tokens))
            epochs = float(self.hyperparams.get("epochs", 2))
            params_b = max(0.3, float(base_model.params_b or 4.0))
            rate = _TOKENS_PER_SEC_AT_4B.get(hardware.accelerator, _TOKENS_PER_SEC_AT_4B["cpu"]) * (4.0 / params_b)
            estimate = (tokens * epochs / rate) / 60.0
        self.plan_result = Plan(
            name=self.name,
            recipe=self.recipe,
            base=base_model,
            hardware=hardware,
            candidates=recommend(hardware),
            target=str(self.target),
            card=self.dataset.card,
            est_minutes=estimate,
            bundle_dir=str(self.bundle_dir),
        )
        return self.plan_result

    # ------------------------------------------------------------------- run

    def run(
        self,
        *,
        backend: Any = None,
        runner: Optional[Union[Runner, str, Callable[..., Runner]]] = None,
        on_event: Optional[Callable[[Mapping[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """Train on the target. Streams events to ``on_event``."""
        job = self._ensure_built()
        if runner is None:
            active = get_runner(job.get("target") or "auto")
        elif isinstance(runner, Runner):
            active = runner
        elif callable(runner) and not isinstance(runner, str):
            active = runner()
        else:
            active = get_runner(runner)
        result = active.run(self.bundle_dir, backend=backend, on_event=on_event)
        self.report = result
        return result

    # -------------------------------------------------------------- evaluate

    def serve(
        self,
        *,
        runtime: str = "auto",
        base: bool = False,
        port: Optional[int] = None,
        adapter: Optional[str] = None,
        **options: Any,
    ) -> "ModelServer":
        """Create a local server for the tuned model (or the base with ``base=True``).

        Returns a ``ModelServer``; call ``.start()``, use it as a context
        manager, or pass it to ``contextlib``/``server.stop()``.
        """
        from .serving import serve as serve_model

        job = self._ensure_built()
        if adapter is None and not base:
            candidate = self.bundle_dir / "outputs" / "adapter"
            if candidate.exists():
                adapter = str(candidate)
        return serve_model(
            str(job.get("base")), runtime=runtime, adapter=adapter, port=port, **options
        )

    def evaluate(
        self,
        *,
        tuned_predictor: Optional[Predictor] = None,
        base_predictor: Optional[Predictor] = None,
        margin: float = 0.0,
        runtime: str = "auto",
        max_tokens: int = 256,
        judge: Optional[Judge] = None,
    ) -> ScoreCard:
        """The scorecard gate: tuned (and base) on held-out cases, tuned on fit.

        With no predictors, local servers are started for the base and tuned
        models (via ``serve()``), scored, and stopped again.
        """
        import contextlib

        from .eval import http_predictor
        from .serving import running

        self._ensure_built()
        with contextlib.ExitStack() as stack:
            if tuned_predictor is None:
                tuned_server = stack.enter_context(running(self.serve(runtime=runtime)))
                tuned_predictor = http_predictor(
                    tuned_server.base_url, tuned_server.model, max_tokens=max_tokens
                )
                if base_predictor is None:
                    base_server = stack.enter_context(running(self.serve(runtime=runtime, base=True)))
                    base_predictor = http_predictor(
                        base_server.base_url, base_server.model, max_tokens=max_tokens
                    )
            return self._score(tuned_predictor, base_predictor, margin, judge)

    def _score(
        self,
        tuned_predictor: Predictor,
        base_predictor: Optional[Predictor],
        margin: float,
        judge: Optional[Judge] = None,
    ) -> ScoreCard:
        train = read_jsonl(self.bundle_dir / "data" / "train.jsonl")
        holdout = read_jsonl(self.bundle_dir / "data" / "holdout.jsonl")
        if not any(True for r in holdout if r.get("kind") == "completion"):
            raise ValueError("no held-out completion records to score — build with holdout > 0 on eval or files data")
        card = scorecard(train, holdout, tuned_predictor, base_predictor, margin=margin, judge=judge)
        self.scorecard = card
        outputs = self.bundle_dir / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        payload = {
            "scorecard": card.as_dict(),
            "evaluated_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        }
        (outputs / "eval.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        report_path = outputs / "report.json"
        report: Dict[str, Any] = {}
        if report_path.exists():
            try:
                report = json.loads(report_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                report = {}
        report["scorecard"] = card.as_dict()
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return card

    # ------------------------------------------------------- quant variants

    def export_quant(
        self,
        spec: str,
        *,
        out: Any = None,
        source: Any = None,
        llama_dir: Any = None,
        auto_install: Optional[bool] = None,
        log: Optional[Callable[[str], None]] = None,
    ) -> Variant:
        """Export a GGUF (``gguf:q4_k_m``/``q4_k_m``) or MLX (``mlx:4bit``) variant."""
        from .exports import export_variant

        self._ensure_built()
        variant = export_variant(
            self.bundle_dir, spec, out_dir=out, source=source, llama_dir=llama_dir,
            auto_install=auto_install, log=log,
        )
        manifest_path = self.bundle_dir / "outputs" / "manifest.json"
        if not manifest_path.exists():
            job = self.job or {}
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text(json.dumps({
                "name": self.name, "base": {"id": job.get("base")},
                "variants": [],
            }, indent=2, ensure_ascii=False), encoding="utf-8")
        from .variants import update_manifest_variant

        update_manifest_variant(manifest_path, variant.as_dict())
        self.variants = [v for v in self.variants if v.get("id") != variant.id] + [variant.as_dict()]
        return variant

    def export_quants(self, specs: Sequence[str], **options: Any) -> List[Variant]:
        """Export several specs (for example ``["gguf:q4_k_m", "gguf:q8_0", "mlx:4bit"]``)."""
        return [self.export_quant(spec, **options) for spec in specs]

    def evaluate_variant(
        self,
        variant: Dict[str, Any],
        *,
        runtime: Optional[str] = None,
        judge: Any = None,
        max_tokens: int = 64,
        log: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        """Score one exported variant on the bundle's held-out completion cases."""
        from contextlib import ExitStack

        from .eval import http_predictor, scorecard
        from .serving import running
        from .variants import update_manifest_variant

        self._ensure_built()
        path = variant.get("path")
        if not path:
            raise ValueError("variant %r has no path" % variant.get("id"))
        fmt = variant.get("format")
        chosen_runtime = runtime or {"mlx": "mlx", "gguf": "llamacpp"}.get(fmt, "transformers")
        from .serving import ModelServer

        with ExitStack() as stack:
            server = stack.enter_context(running(ModelServer(str(path), runtime=chosen_runtime)))
            predictor = http_predictor(server.base_url, server.model, max_tokens=max_tokens)
            train = read_jsonl(self.bundle_dir / "data" / "train.jsonl")
            holdout = read_jsonl(self.bundle_dir / "data" / "holdout.jsonl")
            card = scorecard(train, holdout, predictor, None, judge=judge)
        data = card.as_dict()
        if self.scorecard is not None:
            data["reference_tuned"] = self.scorecard.tuned.pass_rate
        variant = dict(variant)
        variant["scorecard"] = data
        if log:
            log("variant %s held-out %.2f (n=%d)" % (variant.get("id"), card.tuned.pass_rate, card.tuned.n))
        (Path(path).parent / "scorecard.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
        update_manifest_variant(self.bundle_dir / "outputs" / "manifest.json", variant)
        self.variants = [v for v in self.variants if v.get("id") != variant.get("id")] + [variant]
        return variant

    def evaluate_variants(self, **options: Any) -> List[Dict[str, Any]]:
        """Evaluate every exported variant that has a path; return variant dicts."""
        self._ensure_built()
        manifest_path = self.bundle_dir / "outputs" / "manifest.json"
        variants = list(self.variants)
        if not variants and manifest_path.exists():
            variants = list(json.loads(manifest_path.read_text(encoding="utf-8")).get("variants") or [])
        out = []
        for variant in variants:
            if not variant.get("path"):
                out.append(variant)
                continue
            out.append(self.evaluate_variant(variant, **options))
        self.variants = out
        return out

    def variant_table(self) -> str:
        return variant_table(self.variants)

    # ---------------------------------------------------------------- deploy

    def package(
        self,
        *,
        target: str = "ollama",
        out: Any = None,
        quant: Optional[str] = "auto",
        chat: bool = False,
        title: Optional[str] = None,
        system_prompt: Optional[str] = None,
        vendor_wllama: bool = False,
    ) -> Dict[str, Any]:
        """Export and register the tuned model for a serving target."""
        job = self._ensure_built()
        score: Optional[Dict[str, Any]] = None
        if self.scorecard is not None:
            score = self.scorecard.as_dict()
        else:
            eval_path = self.bundle_dir / "outputs" / "eval.json"
            if eval_path.exists():
                try:
                    score = json.loads(eval_path.read_text(encoding="utf-8")).get("scorecard")
                except json.JSONDecodeError:
                    score = None
        lineage = {
            "dataset_sha1": job.get("dataset_sha1"),
            "recipe": job.get("recipe"),
            "target": job.get("target"),
        }
        if system_prompt is None and job.get("system"):
            # The chat page inherits the system prompt used while training.
            system_prompt = job.get("system")
        result = package_artifacts(
            self.bundle_dir, self.name, target,
            out_dir=out, quant=quant, base_id=job.get("base", "base"),
            scorecard=score, lineage=lineage,
            chat=chat, title=title, system_prompt=system_prompt, vendor_wllama=vendor_wllama,
        )
        try:
            from circuitflow.state import register_model

            record = register_model(
                self.name,
                bundle_path=str(self.bundle_dir),
                manifest_path=result.get("manifest"),
                entry=result.get("entry"),
                scorecard=score,
                lineage=lineage,
                metadata={"target": target, "bundle": str(self.bundle_dir)},
            )
            if record is not None:
                self.registered = record
                result["model_version"] = record["version"]
                result["model_hash"] = record["hash"]
        except Exception:
            # The portable bundle is complete even when the local ledger is off.
            pass
        return result

    def promote(self, alias: str = "prod", *, version: Optional[int] = None,
                by: Optional[str] = None, note: str = "") -> Dict[str, Any]:
        """Point a model alias (`prod`, `staging`, ...) at this packaged version."""
        from circuitflow.state import promote_model, resolve_model_ref

        if version is None:
            version = (self.registered or {}).get("version")
            if version is None:
                record = resolve_model_ref(self.name)
                if record is not None:
                    version = record.get("version")
        if version is None:
            raise RuntimeError("package the model before promoting it")
        record = promote_model(self.name, int(version), alias=alias, by=by, note=note)
        if record is None:
            raise RuntimeError("state ledger is disabled (set CIRCUITFLOW_STATE=on)")
        return record

    def rollback(self, alias: str = "prod", *, by: Optional[str] = None,
                 note: str = "") -> Dict[str, Any]:
        """Move an alias back to its previous promoted version."""
        from circuitflow.state import rollback_model

        record = rollback_model(self.name, alias=alias, by=by, note=note)
        if record is None:
            raise RuntimeError("state ledger is disabled (set CIRCUITFLOW_STATE=on)")
        return record

    # ------------------------------------------------------------ from disk

    def deploy(self, destination: str = "huggingface", **options: Any) -> Dict[str, Any]:
        """Deploy a bundled model somewhere real.

        - ``"huggingface"``: upload adapter / merged / GGUF to a Hub repo
          (``repo=...``, ``kind="adapter"|"merged"|"gguf"``, ``private=True``).
        - ``"local"``: start a local OpenAI-compatible server and return it
          (call ``.stop()`` or use it as a context manager); pass ``runtime=``
          (``transformers``/``mlx``/``llamacpp``/``vllm``) and ``port=``.
        - SSH / cloud destinations are not automated yet — run
          ``job.package(...)`` and copy the generated folder there.
        """
        self._ensure_built()
        dest = (destination or "").lower()
        if dest in ("huggingface", "hf"):
            from .hub import push_to_hub

            return push_to_hub(self.bundle_dir, self.name, **options)
        if dest == "local":
            runtime = options.pop("runtime", "transformers")
            port = options.pop("port", None)
            server = self.serve(runtime=runtime, port=port, **options)
            return server.start()  # type: ignore[return-value]
        if dest.startswith("ssh://") or dest in ("aws", "gcp", "azure", "kubernetes", "slurm", "circuit"):
            raise NotImplementedError(
                "deploy destination %r is not automated yet: run job.package(...) and copy the "
                "generated folder to that machine/cloud runtime (see the guide)" % destination
            )
        raise ValueError("unknown deploy destination %r (use 'huggingface' or 'local')" % destination)

    @classmethod
    def from_bundle(cls, bundle_dir: Any) -> "FineTuneJob":
        """Load a bundle written by build() (or carried to another machine)."""
        bundle = Path(bundle_dir)
        job_path = bundle / "job.json"
        if not job_path.exists():
            raise FileNotFoundError("no job.json in %s" % bundle)
        job = json.loads(job_path.read_text(encoding="utf-8"))
        obj = cls.__new__(cls)
        obj.name = job.get("name", bundle.name)
        obj.data = None
        obj.base = job.get("base", "auto")
        obj.recipe = job.get("recipe", "sft")
        obj.eval = job.get("eval")
        obj.target = job.get("target", "auto")
        obj.holdout = float(job.get("holdout", 0.2))
        obj.val = float(job.get("val", 0.0))
        obj.seed = int(job.get("seed", 0))
        obj.system = job.get("system")
        obj.kind = job.get("kind")
        obj.prompt = obj.response = obj.train_on = None
        obj.max_chars = 1500
        obj.hyperparams = dict(job.get("hyperparams") or DEFAULT_HYPERPARAMS)
        obj.bundle_dir = bundle
        obj.dataset = None
        obj.job = job
        obj.plan_result = None
        obj.report = None
        obj.scorecard = None
        obj.variants = []
        obj.registered = None
        variant_manifest = bundle / "outputs" / "manifest.json"
        if variant_manifest.exists():
            try:
                obj.variants = list(json.loads(variant_manifest.read_text(encoding="utf-8")).get("variants") or [])
            except json.JSONDecodeError:
                obj.variants = []
        eval_path = bundle / "outputs" / "eval.json"
        if eval_path.exists():
            try:
                card = json.loads(eval_path.read_text(encoding="utf-8")).get("scorecard") or {}
                obj.scorecard = ScoreCard(
                    base=EvalScore(**card.get("base", {})),
                    tuned=EvalScore(**card.get("tuned", {})),
                    fit=EvalScore(**card.get("fit", {})),
                    margin=float(card.get("margin", 0.0)),
                    promoted=bool(card.get("promoted", False)),
                )
            except Exception:
                obj.scorecard = None
        return obj


def fine_tune(name: str, data: Any, **options: Any) -> FineTuneJob:
    """Start a fine-tuning job. ``job.plan() · job.run() · job.evaluate() · job.package() · job.deploy()``."""
    return FineTuneJob(name, data, **options)
