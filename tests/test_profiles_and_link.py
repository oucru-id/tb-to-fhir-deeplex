"""End-to-end tests for FHIR_GENOMIC + FHIR_LINK: profiles, PHI-free guarantee, mapping, POST/PUT."""

import base64
import json
import re

import pytest

from conftest import MAPPED_SAMPLES, PATIENT_MAPPING, SYNTHETIC_SAMPLES, SYNTHETIC_XLSX, read_json, run_script

UUID_URN_RE = re.compile(r"^urn:uuid:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def all_references(node, out):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "reference":
                out.append(value)
            else:
                all_references(value, out)
    elif isinstance(node, list):
        for item in node:
            all_references(item, out)
    return out


def run_chain(tmp_path, profile="generic", request_method="PUT", require_mapping=False):
    ext_dir = tmp_path / "extracted"
    gen_dir = tmp_path / "genomic"
    bun_dir = tmp_path / "bundle"
    gen_dir.mkdir(parents=True, exist_ok=True)

    run_script("deeplex_extract.py", "--input", SYNTHETIC_XLSX, "--outdir", ext_dir)
    genomic_files = []
    for sid in SYNTHETIC_SAMPLES:
        out_path = gen_dir / f"{sid}.genomic.fhir.json"
        run_script(
            "tbfhir_genomic.py",
            "--variants_json", ext_dir / "variants" / f"{sid}.variants.json",
            "--sample_id", sid,
            "--lineage_json", ext_dir / "lineage" / f"{sid}.lineage.json",
            "--coverage_json", ext_dir / "coverage" / f"{sid}.coverage.json",
            "--output", out_path,
            "--fhir_profile", profile,
            "--pipeline_version", "2.0.0",
            "--coverage_min_depth", "10",
            "--coverage_min_breadth", "0.95",
        )
        genomic_files.append(out_path)

    link_args = [
        "--genomic", *genomic_files,
        "--patient_mapping", PATIENT_MAPPING,
        "--fhir_profile", profile,
        "--bundle_request_method", request_method,
        "--outdir", bun_dir,
    ]
    if require_mapping:
        link_args.append("--require_mapping")
    link_proc = run_script("link_fhir_bundle.py", *link_args, check=not require_mapping)
    return ext_dir, gen_dir, bun_dir, link_proc


def test_generic_bundles_and_classifications(tmp_path):
    _ext, gen_dir, bun_dir, _proc = run_chain(tmp_path, profile="generic")

    expected_classes = {
        "RR01": "RR-TB",
        "MDR01": "MDR-TB",
        "XDR01": "XDR-TB",
        "HR01": "HR-TB",
        "PAN01": "No resistance detected - partial",
        "LOWCOV01": "Drug-resistant - rifampicin not assessable",
        "ND01": "Indeterminate",
        "TB_001": "RR-TB",
    }

    for sid, expected_cls in expected_classes.items():
        path = gen_dir / f"{sid}.genomic.fhir.json"
        text = path.read_text(encoding="utf-8")
        assert "kemkes" not in text.lower()
        assert "sys-ids" not in text.lower()

        bundle = read_json(path)
        assert bundle["type"] == "collection"
        rtypes = {e["resource"]["resourceType"] for e in bundle["entry"]}
        assert rtypes <= {"DiagnosticReport", "Observation", "Device", "Provenance"}
        for entry in bundle["entry"]:
            assert UUID_URN_RE.match(entry["fullUrl"])

        report = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "DiagnosticReport")
        assert report["meta"]["profile"] == [
            "http://hl7.org/fhir/uv/genomics-reporting/StructureDefinition/genomic-report"
        ]
        assert report["code"]["coding"][0]["code"] == "51969-4"
        assert report["conclusionCode"][0]["text"] == expected_cls
        assert "specimen" not in report
        html = base64.b64decode(report["presentedForm"][0]["data"]).decode("utf-8")
        assert expected_cls in html

    # Verify linked transaction bundles
    bundles = sorted(bun_dir.glob("*.bundle.fhir.json"))
    assert len(bundles) == len(MAPPED_SAMPLES)
    for path in bundles:
        bundle = read_json(path)
        assert bundle["type"] == "transaction"
        full_urls = {e["fullUrl"] for e in bundle["entry"]}
        refs = all_references([e["resource"] for e in bundle["entry"]], [])
        for r in refs:
            assert r in full_urls or r.startswith("Patient/11111111-1111-4111-8111-"), f"dangling ref {r}"
            assert not r.endswith("-patient")
        assert all(e["request"]["method"] == "PUT" for e in bundle["entry"])


def test_satusehat_profile_and_post_mode(tmp_path):
    _ext, gen_dir, bun_dir, _proc = run_chain(tmp_path, profile="satusehat", request_method="POST")

    rr = read_json(gen_dir / "RR01.genomic.fhir.json")
    report = next(e["resource"] for e in rr["entry"] if e["resource"]["resourceType"] == "DiagnosticReport")
    assert report["meta"]["profile"] == [
        "http://hl7.org/fhir/uv/genomics-reporting/StructureDefinition/genomics-report"
    ]
    assert report["code"]["coding"][0]["code"] == "81247-9"
    assert any(t["code"] == "genomics" for t in report["meta"]["tag"])

    # Verify SP000800 codon change and http://varnomen.hgvs.org in satusehat variant
    var_obs = next(
        e["resource"] for e in rr["entry"]
        if e["resource"]["resourceType"] == "Observation"
        and e["resource"]["code"]["coding"][0]["code"] == "69548-6"
    )
    comp_codes = {c["code"]["coding"][0]["code"] for c in var_obs["component"]}
    assert "SP000800" in comp_codes
    assert "48005-3" in comp_codes

    # Verify POST transaction bundle removes ids and sets Kemkes Bundle profile
    tx = read_json(bun_dir / "RR01.bundle.fhir.json")
    assert tx["meta"]["profile"] == ["https://fhir.kemkes.go.id/r4/StructureDefinition/Bundle"]
    for entry in tx["entry"]:
        assert entry["request"]["method"] == "POST"
        assert "id" not in entry["resource"]


def test_require_mapping_fails_on_unmapped_samples(tmp_path):
    _ext, _gen, _bun, proc = run_chain(tmp_path, profile="generic", require_mapping=True)
    assert proc.returncode != 0
    assert "LOWCOV01" in proc.stderr and "ND01" in proc.stderr


def test_external_refs_json_mode(tmp_path):
    ext_dir = tmp_path / "extracted"
    gen_path = tmp_path / "TB_001.genomic.fhir.json"
    run_script("deeplex_extract.py", "--input", SYNTHETIC_XLSX, "--outdir", ext_dir)
    run_script(
        "tbfhir_genomic.py",
        "--variants_json", ext_dir / "variants" / "TB_001.variants.json",
        "--sample_id", "TB_001",
        "--lineage_json", ext_dir / "lineage" / "TB_001.lineage.json",
        "--coverage_json", ext_dir / "coverage" / "TB_001.coverage.json",
        "--output", gen_path,
    )
    refs_file = tmp_path / "external_refs.json"
    refs_file.write_text(json.dumps({"TB_001": {"Patient": "P-EXT-001"}}), encoding="utf-8")
    out_dir = tmp_path / "linked"
    run_script(
        "link_fhir_bundle.py",
        "--genomic", gen_path,
        "--external_refs", refs_file,
        "--outdir", out_dir,
    )
    tx = read_json(out_dir / "TB-001.bundle.fhir.json")
    refs = all_references([e["resource"] for e in tx["entry"]], [])
    assert "Patient/P-EXT-001" in refs
