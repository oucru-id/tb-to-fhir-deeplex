"""Shared pytest fixtures and CLI script runner."""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"
TESTS = ROOT / "tests"
DATA = TESTS / "data"
FIXTURES = TESTS / "fixtures"
SYNTHETIC_XLSX = DATA / "deeplex_synthetic.xlsx"
PATIENT_MAPPING = FIXTURES / "patient_mapping.csv"

SYNTHETIC_SAMPLES = ["RR01", "MDR01", "XDR01", "HR01", "PAN01", "LOWCOV01", "ND01", "TB_001"]
MAPPED_SAMPLES = ["RR01", "MDR01", "XDR01", "HR01", "PAN01", "TB_001"]


def run_script(script_name, *args, cwd=None, check=True, env=None):
    merged_env = dict(os.environ)
    merged_env["PYTHONPATH"] = str(BIN) + (
        os.pathsep + merged_env["PYTHONPATH"] if merged_env.get("PYTHONPATH") else ""
    )
    merged_env.setdefault("TBFHIR_FIXED_TIMESTAMP", "2026-01-15T00:00:00+00:00")
    if env:
        merged_env.update(env)
    return subprocess.run(
        [sys.executable, str(BIN / script_name), *[str(a) for a in args]],
        cwd=cwd,
        env=merged_env,
        capture_output=True,
        text=True,
        check=check,
    )


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))
