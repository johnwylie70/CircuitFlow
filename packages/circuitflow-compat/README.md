# CircuitFlow has been renamed to Cogerra

**This package is a compatibility metapackage.** CircuitFlow is now
[Cogerra](https://www.circuitry.dev/cogerra) — the AI stack for Python by
John Wylie.

```bash
pip install cogerra
```

```python
from cogerra import flow, agent, factory
```

Installing `circuitflow` pulls in `cogerra` and keeps `import circuitflow`
working through a compatibility shim (with a migration warning). Update
imports to `cogerra`; the old name is kept only for existing projects.

- Product: https://www.circuitry.dev/cogerra
- Docs: https://www.circuitry.dev/cogerra/docs
- Source: https://github.com/johnwylie70/Cogerra
