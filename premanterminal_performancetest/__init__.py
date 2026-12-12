"""Thin console-script wrapper.

The real tool is the single file ``premanterminal-performancetest.py`` in the project root.
Its name contains hyphens, so it cannot be imported normally; this wrapper loads it by path.
Use an *editable* install (``pip install -e .`` / ``pipx install --editable .``) so the root
file is found next to this package, or set PTPERF_SCRIPT to the file's absolute path.
"""
import importlib.util
import os
import sys
from pathlib import Path

SCRIPT_NAME = "premanterminal-performancetest.py"


def _locate() -> Path:
    env = os.environ.get("PTPERF_SCRIPT")
    candidates = [Path(env)] if env else []
    candidates += [Path(__file__).resolve().parent.parent / SCRIPT_NAME, Path(__file__).resolve().parent / SCRIPT_NAME]
    for c in candidates:
        if c.is_file():
            return c
    sys.exit(f"Cannot find {SCRIPT_NAME}. Install with 'pip install -e .' from the project folder "
             f"or set PTPERF_SCRIPT=/path/to/{SCRIPT_NAME}")


def main() -> int:
    script = _locate()
    spec = importlib.util.spec_from_file_location("ptperf_main", script)
    module = importlib.util.module_from_spec(spec)
    sys.modules["ptperf_main"] = module  # required for @dataclass with postponed annotations
    spec.loader.exec_module(module)
    return module.main()
