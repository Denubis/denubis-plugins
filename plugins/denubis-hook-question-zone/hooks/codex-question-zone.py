#!/usr/bin/env python3
# /// script
# requires-python = ">=3.14"
# dependencies = ["websockets==16.0"]
# [tool.ty.environment]
# python-version = "3.14"
# root = ["."]  # resolve the sibling package, as uv run does
# ///

"""Search for an earlier answer to a native Codex question once it is shown."""

from question_zone_codex.runtime import main

if __name__ == "__main__":
    raise SystemExit(main())
