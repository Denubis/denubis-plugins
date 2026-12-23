"""Load a script by its path, for tests of a file that no package holds."""

from __future__ import annotations

import importlib.util
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path
    from types import ModuleType


def load_script(name: str, path: Path) -> ModuleType:
    """Run the file at `path` as a new module called `name`, and return it.

    Every call runs the file again. The module stays in `sys.modules` under `name`,
    in place of any earlier one.
    """
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"not a Python file: {path}")
    module = importlib.util.module_from_spec(spec)
    # Before it runs, because dataclasses resolves deferred annotations through
    # sys.modules while the class is being made.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module
