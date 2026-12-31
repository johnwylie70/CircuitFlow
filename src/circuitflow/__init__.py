"""Backward-compatibility shim for the former ``circuitflow`` package name.

``import circuitflow`` (and submodules such as ``circuitflow.fleet``) now
resolve to :mod:`cogerra`. Existing projects keep working during the rename;
new code should import ``cogerra`` directly.
"""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.machinery
import sys
import warnings

import cogerra as _cogerra

warnings.warn(
    "CircuitFlow has been renamed to Cogerra. Install/use `cogerra` and update "
    "imports to `from cogerra import ...`; the `circuitflow` shim is kept for "
    "compatibility and will be removed in a future release.",
    FutureWarning,
    stacklevel=2,
)

_OLD = __name__
_NEW = "cogerra"

# Re-export the public surface of cogerra on the shim module.
for _name in dir(_cogerra):
    if _name.startswith("__") and _name != "__version__":
        continue
    globals()[_name] = getattr(_cogerra, _name)
globals()["CircuitFlowError"] = getattr(_cogerra, "CircuitFlowError", None)


class _LegacyFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Map ``circuitflow.*`` imports onto ``cogerra.*`` without duplicating code."""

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
