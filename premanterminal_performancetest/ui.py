"""Entry point `premanterminal-performancetest-ui`: memuat ui/server.py dari root repo.
Butuh instalasi editable (pip install -e .), sama seperti wrapper CLI."""
import importlib.util
import sys
from pathlib import Path


def main():
    p = Path(__file__).resolve().parent.parent / "ui" / "server.py"
    if not p.is_file():
        sys.exit("ui/server.py tidak ditemukan. Gunakan instalasi editable: pip install -e .")
    spec = importlib.util.spec_from_file_location("ptperf_ui_server", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.main()
