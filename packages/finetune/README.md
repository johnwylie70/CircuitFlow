# circuitflow-finetune

Domain fine-tuning for [CircuitFlow](https://www.circuitry.dev/circuitflow):
**download an open model from Hugging Face → fine-tune it on your data → prove
it on held-out evals → export measured quants → package and deploy it** (local
server, llama.cpp/Ollama/vLLM, a static browser chat page, or Hugging Face Hub).

The light layer uses only the Python standard library. Trainer stacks (MLX on
Apple Silicon, CUDA/ROCm PyTorch + PEFT), llama.cpp tools and `huggingface_hub`
are detected and installed when first needed.

```bash
pip install "circuitflow[finetune]"     # or: pip install -e packages/finetune
```

```python
from circuitflow_finetune import download_model, fine_tune

ref = download_model("Qwen/Qwen3-4B", dest="models/qwen3-4b")
job = fine_tune(
    "support-routing",
    "examples/finetune/support_evals.csv",
    base=ref["path"],
    system="Return one routing code for the ticket.",
    holdout=0.2,
)
print(job.plan())
job.run()
print(job.evaluate())                    # base vs tuned on held-out cases

job.export_quants(["gguf:q4_k_m"])       # score each quant on the same split
job.evaluate_variants()
job.package(target="wasm", out="site", chat=True, title="Support Routing")  # local artifacts
job.deploy("huggingface", repo="acme/support-routing", kind="adapter")      # upload (needs HF_TOKEN)
server = job.deploy("local", runtime="transformers", port=8080)             # run here
```

- `package(...)` writes files/scripts locally; `deploy(...)` sends or runs
  (`huggingface`, `local`; SSH/cloud deployment is not automated yet).
- Browser chat: `circuitflow finetune chat site/models/support-routing --port 8080`.
- Search models: `circuitflow finetune search "qwen3*"`.
- Check HF access without uploading: `circuitflow finetune hub-check --repo acme/support-routing`.

Docs: [Fine-tuning](https://www.circuitry.dev/circuitflow/fine-tuning) ·
[Guide: HF → browser chat](https://www.circuitry.dev/circuitflow/hf-to-browser) ·
[Training data](https://www.circuitry.dev/circuitflow/training-data) ·
[Portable models](https://www.circuitry.dev/circuitflow/portable-models) ·
[API](https://www.circuitry.dev/circuitflow/finetune-api) ·
[CLI](https://www.circuitry.dev/circuitflow/finetune-cli)
