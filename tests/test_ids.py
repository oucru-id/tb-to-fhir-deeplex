"""Sample identity, FHIR ID limits, and end-to-end sample-mismatch guards."""

import pytest

from conftest import SYNTHETIC_XLSX, run_script
from tbfhir_common import fhir_id, lookup_sample


def test_lookup_is_exact_and_no_prefix_matching():
    records = {"TB_001": "a", "TB_002": "b"}
    assert lookup_sample(records, "TB_001") == "a"
    assert lookup_sample(records, "TB-001") == "a"
    assert lookup_sample(records, "TB") is None
    assert lookup_sample(records, "TB_003") is None


def test_lookup_rejects_ambiguous_sanitised_ids():
    with pytest.raises(ValueError):
        lookup_sample({"TB_001": 1, "TB.001": 2}, "TB-001")


def test_fhir_id_limit():
    assert fhir_id("TB_001", "genomic-report") == "TB-001-genomic-report"
    with pytest.raises(ValueError):
        fhir_id("x" * 70)


def test_mismatched_coverage_file_rejected(tmp_path):
    run_script("deeplex_extract.py", "--input", SYNTHETIC_XLSX, "--outdir", tmp_path)
    proc = run_script(
        "tbfhir_genomic.py",
        "--variants_json", tmp_path / "variants" / "RR01.variants.json",
        "--sample_id", "RR01",
        "--lineage_json", tmp_path / "lineage" / "RR01.lineage.json",
        "--coverage_json", tmp_path / "coverage" / "HR01.coverage.json",
        "--output", tmp_path / "out.json",
        check=False,
    )
    assert proc.returncode != 0
    assert "not 'RR01'" in proc.stderr
