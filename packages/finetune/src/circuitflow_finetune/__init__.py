"""Backward-compatibility shim for the former ``circuitflow_finetune`` package.

Imports now resolve to :mod:`cogerra_finetune`.
"""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.machinery
import sys
import warnings

import cogerra_finetune as _cogerra_finetune

warnings.warn(
    "CircuitFlow has been renamed to Cogerra. Install/use `cogerra-finetune` and "
    "update imports to `from cogerra_finetune import ...`; the "
    "`circuitflow_finetune` shim is kept for compatibility and will be removed "
    "in a future release.",
    FutureWarning,
    stacklevel=2,
)

_OLD = __name__
_NEW = "cogerra_finetune"

for _name in dir(_cogerra_finetune):
    if _name.startswith("__") and _name not in ("__version__",):
        continue
    globals()[_name] = getattr(_cogerra_finetune, _name)


class _LegacyFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith(_OLD + "."):
            return importlib.machinery.ModuleSpec(fullname, self)
        return None

    def create_module(self, spec):
        target = _NEW + spec.name[len(_OLD):]
        module = importlib.import_module(target)
        sys.modules[spec.name] = module
        parent_name, _, child = spec.name.rpartition(".")
        parent = sys.modules.get(parent_name)
        if parent is not None:
            setattr(parent, child, module)
        return module

    def exec_module(self, module):
        return None


if not any(isinstance(f, _LegacyFinder) for f in sys.meta_path):
    sys.meta_path.insert(0, _LegacyFinder())
