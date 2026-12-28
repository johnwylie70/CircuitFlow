"""CLI for CircuitFlow fine-tuning (headless, stage by stage).

    circuitflow-finetune doctor
    circuitflow-finetune targets
    circuitflow-finetune data evals/support.csv --kind evals --out support.jsonl
    circuitflow-finetune plan --name support-triage --data evals/support.csv --bundle .circuitflow/finetune/support-triage
    circuitflow-finetune run .circuitflow/finetune/support-triage
    circuitflow-finetune eval .circuitflow/finetune/support-triage --tuned-url http://localhost:8080/v1 --tuned-model support-triage
    circuitflow-finetune deploy .circuitflow/finetune/support-triage --target ollama
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import __version__
from .builders import BUILDERS, build_dataset
from .catalog import CATALOG, RECIPES, detect_hardware, recommend
from .deploy import PACKAGE_TARGETS
from .job import FineTuneJob, fine_tune
from .records import data_card, read_jsonl, write_jsonl
from .runners import get_runner


def _fmt_seconds(seconds: float) -> str:
    seconds = float(seconds)
    if seconds >= 3600:
        return "%dh %dm" % (int(seconds // 3600), int((seconds % 3600) // 60))
    if seconds >= 60:
        return "%dm %ds" % (int(seconds // 60), int(seconds % 60))
    return "%.1fs" % seconds


def _progress(event: Dict[str, Any]) -> None:
    stage = event.get("stage")
    if stage == "train" and event.get("event") == "start":
        print("[train] starting · %s · %s" % (event.get("backend"), event.get("base")), flush=True)
    elif stage == "train" and "step" in event:
        extra = ""
        if event.get("elapsed_seconds") is not None:
            extra = " · %s" % _fmt_seconds(event["elapsed_seconds"])
            if event.get("eta_seconds") is not None:
                extra += " (eta %s)" % _fmt_seconds(event["eta_seconds"])
        print(
            "[train] epoch %s/%s · step %s/%s · loss %s%s"
            % (event.get("epoch"), event.get("epochs"), event.get("step"), event.get("total_steps"), event.get("loss"), extra),
            flush=True,
        )
    elif stage == "train" and event.get("line"):
        print("[train] %s" % event["line"], flush=True)
    elif stage == "train" and event.get("message"):
        print("[train] %s" % event["message"], flush=True)
    elif stage == "train" and event.get("event") == "done":
        extra = (" · " + _fmt_seconds(event["duration_seconds"])) if event.get("duration_seconds") is not None else ""
        print("[train] done · %s%s" % (event.get("report"), extra), flush=True)
    elif event.get("line"):
        print("[%s] %s" % (stage or "log", event["line"]), flush=True)
    elif event.get("message"):
        print("[%s] %s" % (stage or "log", event["message"]), flush=True)


def _cmd_data(args: argparse.Namespace) -> int:
    dataset = build_dataset(
        args.source,
        args.kind,
        holdout=args.holdout,
        val=args.val,
        seed=args.seed,
        name=args.name,
        system=args.system,
        prompt=args.prompt_col,
        response=args.response_col,
        train_on=tuple(args.train_on) if args.train_on else None,
        max_chars=args.max_chars,
    )
    if args.out:
        count = write_jsonl(dataset.records, args.out)
        print(str(dataset.card))
        print("  wrote:      %s (%d records)" % (args.out, count))
    else:
        print(str(dataset.card))
        for record in dataset.records[: args.samples]:
            print(json.dumps(record, ensure_ascii=False)[:300])
    return 0


def _cmd_show(args: argparse.Namespace) -> int:
    records = read_jsonl(args.path)
    print(str(data_card(records, name=Path(args.path).name)))
    return 0


def _cmd_plan(args: argparse.Namespace) -> int:
    job = fine_tune(
        args.name,
        args.data,
        base=args.base,
        recipe=args.recipe,
        eval=args.eval,
        target=args.target,
        holdout=args.holdout,
        val=args.val,
        seed=args.seed,
        system=args.system,
        kind=args.kind,
        prompt=args.prompt_col,
        response=args.response_col,
        train_on=tuple(args.train_on) if args.train_on else None,
        max_chars=args.max_chars,
        out=args.bundle,
    )
    print(str(job.plan()))
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    job = FineTuneJob.from_bundle(args.bundle)
    runner = get_runner(args.target or job.target)
    result = runner.run(job.bundle_dir, on_event=_progress)
    duration = result.get("duration_seconds")
    print("[done] status=%s%s" % (result.get("status"), (" · " + _fmt_seconds(duration)) if duration is not None else ""))
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    job = FineTuneJob.from_bundle(args.bundle)
    assert job.job is not None
    info = {
        "name": job.name,
        "base": job.job.get("base"),
        "recipe": job.job.get("recipe"),
        "target": job.job.get("target"),
        "counts": job.job.get("counts"),
        "dataset_sha1": job.job.get("dataset_sha1"),
    }
    report = Path(args.bundle) / "outputs" / "report.json"
    if report.exists():
        data = json.loads(report.read_text(encoding="utf-8"))
        info["status"] = data.get("status")
        info["training"] = data.get("training")
        info["scorecard"] = data.get("scorecard")
    else:
        info["status"] = "not trained"
    print(json.dumps(info, indent=2, ensure_ascii=False))
    return 0


def _cmd_eval(args: argparse.Namespace) -> int:
    from .eval import http_predictor

    job = FineTuneJob.from_bundle(args.bundle)
    if not args.tuned_url or not args.tuned_model:
        print("eval needs --tuned-url and --tuned-model (any OpenAI-compatible endpoint)", file=sys.stderr)
        return 2
    tuned = http_predictor(args.tuned_url, args.tuned_model, api_key=args.api_key)
    base = None
    if args.base_url and args.base_model:
        base = http_predictor(args.base_url, args.base_model, api_key=args.api_key)
    card = job.evaluate(tuned_predictor=tuned, base_predictor=base, margin=args.margin)
    print(str(card))
    return 0 if card.promoted else 1


def _cmd_package(args: argparse.Namespace) -> int:
    job = FineTuneJob.from_bundle(args.bundle)
    result = job.package(
        target=args.target, out=args.out, quant=args.quant,
        chat=getattr(args, "chat", False), title=getattr(args, "title", None),
        system_prompt=getattr(args, "system_prompt", None),
        vendor_wllama=getattr(args, "vendor_wllama", False),
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if result.get("model_version"):
        try:
            from circuitflow.state import state_db_path

            print(
                "✓ registered %s@%s · hash %s · %s"
                % (job.name, result["model_version"], result.get("model_hash") or "—", state_db_path()),
                file=sys.stderr,
            )
        except Exception:
            print("✓ registered %s@%s" % (job.name, result["model_version"]), file=sys.stderr)
    return 0


def _cmd_promote(args: argparse.Namespace) -> int:
    job = FineTuneJob.from_bundle(args.bundle)
    record = job.promote(args.to, version=args.version, by=args.by, note=args.note)
    if args.json:
        print(json.dumps(record, indent=2, ensure_ascii=False, default=str))
    else:
        extra = (" · previous @%s kept for rollback" % record["previous_version"]
                 if record.get("previous_version") is not None else "")
        print("✓ promoted %s@%s → %s%s" % (job.name, record["version"], args.to, extra))
    return 0


def _cmd_rollback(args: argparse.Namespace) -> int:
    job = FineTuneJob.from_bundle(args.bundle)
    record = job.rollback(args.to, by=args.by, note=args.note)
    if args.json:
        print(json.dumps(record, indent=2, ensure_ascii=False, default=str))
    else:
        print("✓ rolled back %s → %s@%s" % (args.to, job.name, record["version"]))
    return 0


def _cmd_deploy(args: argparse.Namespace) -> int:
    job = FineTuneJob.from_bundle(args.bundle)
    if args.to == "local":
        server = job.deploy("local", runtime=args.runtime, port=args.port)
        print("deployed locally: %s  model: %s" % (server.base_url, server.served_model), flush=True)
        print("Ctrl-C to stop", flush=True)
        try:
            import time

            while True:
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            server.stop()
        return 0
    if not args.repo:
        print("deploy --to huggingface needs --repo org/name", file=sys.stderr)
        return 2
    result = job.deploy("huggingface", repo=args.repo, kind=args.kind, quant=args.quant,
                        private=args.private, token=args.token)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def _cmd_download(args: argparse.Namespace) -> int:
    from .download import download_model

    result = download_model(
        args.repo, dest=args.dest, revision=args.revision, file=args.file,
        gguf_quant=args.gguf, token=args.token, log=lambda m: print("[download] %s" % m, flush=True),
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def _cmd_hub_check(args: argparse.Namespace) -> int:
    from .hub import check_hf_connection

    result = check_hf_connection(token=args.token, repo=args.repo)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if not result.get("authenticated"):
        print(result.get("reason", "not authenticated"), file=sys.stderr)
        return 1
    if not result.get("write_access"):
        print("token has no write access — publishing will fail", file=sys.stderr)
        return 1
    if args.repo and result.get("repo_exists") is False:
        print("repo %s does not exist yet — deploy will create it" % args.repo, file=sys.stderr)
    return 0


def _cmd_chat(args: argparse.Namespace) -> int:
    from .browser import build_chat_site, serve_chat_site

    site = Path(args.site or args.bundle)
    if args.build:
        page = build_chat_site(site, title=args.title or "CircuitFlow model chat")
        print("wrote %s" % page)
    serve_chat_site(site, host=args.host, port=args.port)
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    job = FineTuneJob.from_bundle(args.bundle)
    specs = []
    for item in args.quant or []:
        specs.extend(part.strip() for part in item.split(",") if part.strip())
    if not specs:
        print("export needs --quant (e.g. gguf:q4_k_m, gguf:q8_0, mlx:4bit)", file=sys.stderr)
        return 2
    for spec in specs:
        variant = job.export_quant(
            spec, out=None, llama_dir=args.llama_dir, auto_install=not args.no_install,
            log=lambda m: print("[export] %s" % m, flush=True),
        )
        print("exported %s -> %s (%s GB)" % (variant.id, variant.path, variant.size_gb), flush=True)
    if args.evaluate:
        job.evaluate_variants(max_tokens=args.max_tokens, log=lambda m: print("[eval] %s" % m, flush=True))
    variants = list(job.variants)
    from .variants import variant_table

    print(variant_table(variants))
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    from .serving import ServerError, running, serve

    job = FineTuneJob.from_bundle(args.bundle)
    assert job.job is not None
    model = args.model or job.job.get("base") or "auto"
    adapter = None
    if not args.base:
        candidate = Path(args.bundle) / "outputs" / "adapter"
        if candidate.exists():
            adapter = str(candidate)
    try:
        server = serve(
            model, runtime=args.runtime, adapter=adapter, host=args.host,
            port=args.port, timeout=args.timeout,
        )
        with running(server):
            print("serving %s · runtime %s" % (model, server.runtime), flush=True)
            print("base_url: %s" % server.base_url, flush=True)
            print("model:    %s" % server.served_model, flush=True)
            print("config:   %s" % json.dumps(server.config(), ensure_ascii=False), flush=True)
            print("Ctrl-C to stop", flush=True)
            while True:
                time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nstopped", flush=True)
        return 0
    except ServerError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2


def _cmd_search(args: argparse.Namespace) -> int:
    from .search import search_models

    results = search_models(args.query, source=args.source, limit=args.limit)
    if args.json:
        print(json.dumps(results, indent=2, ensure_ascii=False))
        return 0
    if not results:
        print("no models matched %r" % args.query)
        return 1
    for item in results:
        if item["source"] == "catalog":
            print("%-46s catalog      %sB · %s" % (item["id"], item.get("params_b"), item.get("licence")))
        else:
            extra = []
            if item.get("downloads") is not None:
                extra.append("%s downloads" % item["downloads"])
            if item.get("likes") is not None:
                extra.append("%s likes" % item["likes"])
            if item.get("gated"):
                extra.append("gated")
            print("%-46s huggingface  %s" % (item["id"], " · ".join(extra) or ""))
    return 0


def _cmd_targets(args: argparse.Namespace) -> int:
    hw = detect_hardware()
    print("this machine: %s %s · %s · %s GB RAM%s" % (
        hw.platform, hw.machine, hw.accelerator, hw.memory_gb or "?",
        (", %s %.0f GB VRAM" % (hw.gpu_name, hw.vram_gb)) if hw.vram_gb else ""))
    print("training targets: local (this machine), circuit, ssh://host, kubernetes, slurm (+ plugins)")
    print("package targets:  " + ", ".join(PACKAGE_TARGETS))
    print("deploy:           huggingface (upload), local (start server); ssh/cloud via package + copy")
    print("candidates:")
    for model in recommend(hw):
        print("  %-44s %.1fB · %s · q4 ~%.1f GB" % (model.id, model.params_b, model.licence, model.vram_gb()))
    return 0


def _cmd_install(args: argparse.Namespace) -> int:
    from . import installer

    what = args.what
    if what == "auto":
        plan = installer.recommended_install_plan()
        for label, packages in plan.items():
            print("[install] %s: %s" % (label, " ".join(packages)))
            if packages == ["ollama"]:
                installer.ensure_ollama(log=print)
            elif packages == ["llama-cpp-python[server]"]:
                installer.ensure_llamacpp(log=print)
            else:
                installer.pip_install(packages, log=print)
        return 0
    if what == "mlx":
        installer.pip_install(installer.BACKEND_PACKAGES["mlx"], log=print)
    elif what == "hf":
        installer.pip_install(installer.BACKEND_PACKAGES["hf"], log=print)
    elif what == "llamacpp":
        installer.ensure_llamacpp(log=print)
    elif what == "ollama":
        installer.ensure_ollama(log=print)
    elif what == "vllm":
        installer.pip_install(installer.RUNTIME_PACKAGES["vllm"], log=print)
    print("[install] done")
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    print("circuitflow-finetune %s" % __version__)
    print("python: %s" % sys.version.split()[0])
    present: List[str] = []
    missing: List[str] = []
    for name in ("mlx", "mlx_lm", "torch", "transformers", "peft", "trl", "datasets"):
        if importlib.util.find_spec(name) is not None:
            present.append(name)
        else:
            missing.append(name)
    print("training packages present: %s" % (", ".join(present) or "none"))
    if missing:
        print("not installed: %s" % ", ".join(missing))
    if not any(name in present for name in ("mlx_lm", "torch")):
        print("install a trainer: pip install 'circuitflow[finetune-mlx]' (Apple) or 'circuitflow[finetune-cuda]' (NVIDIA/ROCm)")
    for binary in ("llama-quantize", "llama-server", "ollama", "vllm", "docker", "ssh", "sbatch", "kubectl"):
        found = shutil.which(binary)
        print("%s: %s" % (binary, found or "not found"))
    return 0


def _value(value: Optional[str], fallback: Any) -> Any:
    return fallback if value in (None, "auto") else value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="circuitflow-finetune",
        description="Fine-tune an open model on your data — records, bundle, scorecard, deploy.",
    )
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    sub = parser.add_subparsers(dest="command", required=True)

    data = sub.add_parser("data", help="build typed training records from a source")
    data.add_argument("source")
    data.add_argument("--kind", choices=BUILDERS, default=None)
    data.add_argument("--out", "-o", default=None)
    data.add_argument("--holdout", type=float, default=0.2)
    data.add_argument("--val", type=float, default=0.0)
    data.add_argument("--seed", type=int, default=0)
    data.add_argument("--name", default=None)
    data.add_argument("--system", default=None)
    data.add_argument("--prompt-col", default=None)
    data.add_argument("--response-col", default=None)
    data.add_argument("--train-on", action="append", default=None)
    data.add_argument("--max-chars", type=int, default=1500)
    data.add_argument("--samples", type=int, default=1)
    data.set_defaults(func=_cmd_data)

    show = sub.add_parser("show", help="print the data card for a records JSONL file")
    show.add_argument("path")
    show.set_defaults(func=_cmd_show)

    plan = sub.add_parser("plan", help="build the data bundle and print the plan")
    plan.add_argument("--name", required=True)
    plan.add_argument("--data", required=True)
    plan.add_argument("--kind", choices=BUILDERS, default=None)
    plan.add_argument("--base", default="auto")
    plan.add_argument("--recipe", choices=RECIPES, default="sft")
    plan.add_argument("--eval", default=None)
    plan.add_argument("--target", default="auto")
    plan.add_argument("--holdout", type=float, default=0.2)
    plan.add_argument("--val", type=float, default=0.0)
    plan.add_argument("--seed", type=int, default=0)
    plan.add_argument("--system", default=None)
    plan.add_argument("--prompt-col", default=None)
    plan.add_argument("--response-col", default=None)
    plan.add_argument("--train-on", action="append", default=None)
    plan.add_argument("--max-chars", type=int, default=1500)
    plan.add_argument("--bundle", default=None, help="bundle directory (default .circuitflow/finetune/<name>)")
    plan.set_defaults(func=_cmd_plan)

    run = sub.add_parser("run", help="train a bundle")
    run.add_argument("bundle")
    run.add_argument("--target", default=None, help="override the bundle's target")
    run.set_defaults(func=_cmd_run)

    status = sub.add_parser("status", help="show a bundle's job and training status")
    status.add_argument("bundle")
    status.set_defaults(func=_cmd_status)

    ev = sub.add_parser("eval", help="score a served model on the bundle's held-out cases")
    ev.add_argument("bundle")
    ev.add_argument("--tuned-url", default=None)
    ev.add_argument("--tuned-model", default=None)
    ev.add_argument("--base-url", default=None)
    ev.add_argument("--base-model", default=None)
    ev.add_argument("--api-key", default=None)
    ev.add_argument("--margin", type=float, default=0.0)
    ev.set_defaults(func=_cmd_eval)

    pkg = sub.add_parser("package", help="write deployment artifacts (model files/scripts) into a folder")
    pkg.add_argument("bundle")
    pkg.add_argument("--target", choices=PACKAGE_TARGETS, default="ollama")
    pkg.add_argument("--quant", default="auto", help="variant id/format:id, or auto (default)")
    pkg.add_argument("--out", default=None)
    pkg.add_argument("--chat", action="store_true", help="wasm target: also write the reference browser chat (index.html)")
    pkg.add_argument("--title", default=None)
    pkg.add_argument("--system-prompt", default=None)
    pkg.add_argument("--vendor-wllama", action="store_true", help="wasm chat: vendor the wllama runtime for offline use")
    pkg.set_defaults(func=_cmd_package)

    promo = sub.add_parser("promote", help="point a model alias (prod, staging, ...) at a packaged version")
    promo.add_argument("bundle")
    promo.add_argument("--to", "--alias", dest="to", default="prod", help="alias/stage (default: prod)")
    promo.add_argument("--version", type=int, default=None, help="version to promote (default: latest)")
    promo.add_argument("--by", default=None, help="who is promoting (audit)")
    promo.add_argument("--note", default="", help="promotion note (audit)")
    promo.add_argument("--json", action="store_true")
    promo.set_defaults(func=_cmd_promote)

    rollback = sub.add_parser("rollback", help="move a model alias back to its previous version")
    rollback.add_argument("bundle")
    rollback.add_argument("--to", "--alias", dest="to", default="prod", help="alias/stage (default: prod)")
    rollback.add_argument("--by", default=None)
    rollback.add_argument("--note", default="")
    rollback.add_argument("--json", action="store_true")
    rollback.set_defaults(func=_cmd_rollback)

    dep = sub.add_parser("deploy", help="deploy a packaged model: Hugging Face Hub or a local server")
    dep.add_argument("bundle")
    dep.add_argument("--to", choices=["huggingface", "local"], default="huggingface")
    dep.add_argument("--repo", default=None, help="Hugging Face repo id (org/name)")
    dep.add_argument("--kind", choices=["adapter", "merged", "gguf"], default="adapter")
    dep.add_argument("--quant", default=None, help="GGUF variant when --kind gguf")
    dep.add_argument("--private", action="store_true", default=True)
    dep.add_argument("--public", dest="private", action="store_false")
    dep.add_argument("--token", default=None)
    dep.add_argument("--runtime", default="transformers")
    dep.add_argument("--port", type=int, default=None)
    dep.set_defaults(func=_cmd_deploy)

    dl = sub.add_parser("download", help="download a reference model or a GGUF file from Hugging Face")
    dl.add_argument("repo", help="repo id, e.g. Qwen/Qwen3-4B or Qwen/Qwen3-4B-GGUF")
    dl.add_argument("--dest", default=None, help="local directory (default models/<name>)")
    dl.add_argument("--revision", default="main")
    dl.add_argument("--file", default=None, help="single file to download from the repo")
    dl.add_argument("--gguf", default=None, help="pick a GGUF quant file matching this name (e.g. q4_k_m)")
    dl.add_argument("--token", default=None)
    dl.set_defaults(func=_cmd_download)

    hubchk = sub.add_parser("hub-check", help="read-only Hugging Face connection check (no uploads)")
    hubchk.add_argument("--token", default=None)
    hubchk.add_argument("--repo", default=None, help="optional org/name to check existence/access")
    hubchk.set_defaults(func=_cmd_hub_check)

    chat = sub.add_parser("chat", help="build and serve the reference browser chat for a deployed model folder")
    chat.add_argument("site", nargs="?", default=None, help="deployed model folder (default: with bundle)")
    chat.add_argument("--bundle", default=None, help="model folder alternative")
    chat.add_argument("--build", action="store_true", help="(re)write index.html first")
    chat.add_argument("--title", default=None)
    chat.add_argument("--host", default="127.0.0.1")
    chat.add_argument("--port", type=int, default=8080)
    chat.set_defaults(func=_cmd_chat)

    serve_p = sub.add_parser("serve", help="run the tuned model on a local OpenAI-compatible server")
    serve_p.add_argument("bundle")
    serve_p.add_argument("--runtime", default="auto", choices=["auto", "mlx", "llamacpp", "vllm", "transformers", "ollama"])
    serve_p.add_argument("--base", action="store_true", help="serve the base model instead of the tuned adapter")
    serve_p.add_argument("--model", default=None, help="override the model id/path")
    serve_p.add_argument("--host", default="127.0.0.1")
    serve_p.add_argument("--port", type=int, default=None)
    serve_p.add_argument("--timeout", type=float, default=120.0)
    serve_p.set_defaults(func=_cmd_serve)

    exp = sub.add_parser("export", help="export quantized variants (GGUF / MLX) and optionally score them")
    exp.add_argument("bundle")
    exp.add_argument("--quant", action="append", default=None, help="spec(s): gguf:q4_k_m, gguf:q8_0, mlx:4bit")
    exp.add_argument("--evaluate", action="store_true", help="score each variant on held-out cases")
    exp.add_argument("--llama-dir", default=None, help="llama.cpp directory containing llama-quantize/llama-server")
    exp.add_argument("--no-install", action="store_true")
    exp.add_argument("--max-tokens", type=int, default=64)
    exp.set_defaults(func=_cmd_export)

    search_p = sub.add_parser("search", help="search open models in the catalog and Hugging Face (wildcards like qwen3*)")
    search_p.add_argument("query", help="model id pattern, e.g. 'qwen3*' or 'llama'")
    search_p.add_argument("--source", choices=["auto", "catalog", "huggingface"], default="auto")
    search_p.add_argument("--limit", type=int, default=10)
    search_p.add_argument("--json", action="store_true")
    search_p.set_defaults(func=_cmd_search)

    targets = sub.add_parser("targets", help="show compute, deploy targets and model candidates")
    targets.set_defaults(func=_cmd_targets)

    install = sub.add_parser("install", help="detect and install what this machine needs (use --what to choose)")
    install.add_argument("--what", default="auto", choices=["auto", "mlx", "hf", "llamacpp", "ollama", "vllm"])
    install.set_defaults(func=_cmd_install)

    doctor = sub.add_parser("doctor", help="show what this machine can run and install")
    doctor.set_defaults(func=_cmd_doctor)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    # Windows consoles are often cp1252; never crash on a box-drawing character.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
