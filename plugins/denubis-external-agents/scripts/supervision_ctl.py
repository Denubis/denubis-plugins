#!/usr/bin/env -S uv run --script --python >=3.14 --no-project
# /// script
# requires-python = ">=3.14"
# dependencies = []
#
# [tool.ty.environment]
# python-version = "3.14"
# ///
"""Stdlib-only PEP 723 wrapper for supervision-ctl.

Runs directly from a read-only plugin install via ``uv run --script --python '>=3.14'
--no-project <plugin-root>/scripts/supervision_ctl.py`` without creating a ``.venv`` in
the plugin directory.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path


def main() -> int:
    plugin_src = str(Path(__file__).resolve().parent.parent / "src")
    if plugin_src not in sys.path:
        sys.path.insert(0, plugin_src)
    cli = importlib.import_module("denubis_supervision.cli")
    return int(cli.main())


if __name__ == "__main__":
    raise SystemExit(main())
