# CircuitFlow has been renamed to Cogerra

**This package is a compatibility metapackage.** CircuitFlow is now
[Cogerra](https://www.circuitry.dev/cogerra) — the AI stack for Python by
John Wylie. Fine-tuning lives in `cogerra-finetune`.

```bash
pip install cogerra-finetune
```

```python
from cogerra_finetune import fine_tune
```

Installing `circuitflow-finetune` pulls in `cogerra-finetune` and keeps
`import circuitflow_finetune` working through a compatibility shim (with a
migration warning). Update imports to `cogerra_finetune`; the old name is kept
only for existing projects.

- Product: https://www.circuitry.dev/cogerra
- Docs: https://www.circuitry.dev/cogerra/fine-tuning
- Source: https://github.com/johnwylie70/Cogerra
