"""Unit tests for Deeplex Excel extraction, deduplication, AF parsing, lineage, and coverage."""

from conftest import SYNTHETIC_SAMPLES, SYNTHETIC_XLSX
from deeplex_extract import extract_workbook, infer_effect, normalize_lineage_code, parse_codon_and_af


def test_parse_codon_and_af():
    assert parse_codon_and_af("tcg450ttg\n(18.690)") == ("tcg450ttg", 0.1869)
    assert parse_codon_and_af("cac445gac (100.000)") == ("cac445gac", 1.0)
    assert parse_codon_and_af("delG\n(99.640)") == ("delG", 0.9964)
    assert parse_codon_and_af("c-15t") == ("c-15t", None)


def test_infer_effect():
    assert infer_effect("tcg450ttg", "S450L") == "missense_variant"
    assert infer_effect("cac445cat", "H445H") == "synonymous_variant"
    assert infer_effect("delG", "frameshift") == "frameshift_variant"
    assert infer_effect("c-15t", "n/a") == "upstream_gene_variant"
    assert infer_effect("cag100tag", "Q100*") == "stop_gained"


def test_normalize_lineage_code():
    assert normalize_lineage_code("Lineage 2.2.1") == "lineage2.2.1"
    assert normalize_lineage_code("Lineage 2") == "lineage2"
    assert normalize_lineage_code("Other than 4.9") == "other-than-4.9"
    assert normalize_lineage_code("n/a") == "unknown"


def test_extract_handles_real_sample_ids_and_dedup():
    extracted = extract_workbook(SYNTHETIC_XLSX, resistance_calling="who_and_deeplex")
    assert set(extracted.keys()) == set(SYNTHETIC_SAMPLES)

    # RR01: ethA S266R appeared in both Uncharacterised and Phylo_Syn -> deduplicated to 1 entry
    rr_vars = extracted["RR01"]["variants"]["variants"]
    etha_vars = [v for v in rr_vars if v["gene"] == "ethA"]
    assert len(etha_vars) == 1
    assert etha_vars[0]["category"] == "uncharacterised"
    assert etha_vars[0]["allele_fraction"] == 0.7985

    # RR01: mixed lineage parsed and sorted primary first
    rr_lin = extracted["RR01"]["lineage"]
    assert rr_lin["lineage"] == "lineage2.2.1"
    assert rr_lin["mixed_infection"] is True
    assert len(rr_lin["populations"]) == 2
    assert rr_lin["populations"][0]["percent"] == 79.85
    assert rr_lin["spoligotype"]["octal"] == "000000000003771"
    assert rr_lin["spoligotype"]["sit"] == "1"


def test_extract_filters_uncharact_and_aligns_multidrug_fabg1():
    extracted = extract_workbook(SYNTHETIC_XLSX, resistance_calling="who_and_deeplex")
    mdr_vars = extracted["MDR01"]["variants"]["variants"]
    assert not any(v["codon_change"].lower().startswith("uncharact") for v in mdr_vars)

    fabg1 = [v for v in mdr_vars if v["gene"] == "fabG1"]
    assert len(fabg1) == 1
    by_drug = {p["drug"]: p for p in fabg1[0]["drug_pairs"]}
    assert by_drug["isoniazid"]["resistance_level"] == "Resistant"
    assert by_drug["ethionamide"]["resistance_level"] == "Low"


def test_resistance_calling_who_and_deeplex_vs_who_only():
    both = extract_workbook(SYNTHETIC_XLSX, resistance_calling="who_and_deeplex")
    who_only = extract_workbook(SYNTHETIC_XLSX, resistance_calling="who_only")

    # MDR01 has ahpC g-48a (conf=n/a, level=Resistant) and fabG1 c-15t (WHO Assoc w R)
    # Check specifically ahpC's is_resistant flag under both modes
    ahpc_both = next(v for v in both["MDR01"]["variants"]["variants"] if v["gene"] == "ahpC")
    ahpc_who = next(v for v in who_only["MDR01"]["variants"]["variants"] if v["gene"] == "ahpC")
    assert ahpc_both["drug_pairs"][0]["is_resistant"] is True
    assert ahpc_who["drug_pairs"][0]["is_resistant"] is False


def test_coverage_gating_untargeted_lowcov_and_nd():
    extracted = extract_workbook(SYNTHETIC_XLSX, resistance_calling="who_and_deeplex")

    pan_cov = extracted["PAN01"]["coverage"]
    assert pan_cov["coverage_assessed"] is True
    assert pan_cov["drugs"]["rifampicin"]["assessable"] is True
    for untargeted in ("delamanid", "pretomanid", "cycloserine"):
        assert pan_cov["drugs"][untargeted]["assessable"] is False
        assert "not targeted" in pan_cov["drugs"][untargeted]["reason"]

    low_cov = extracted["LOWCOV01"]["coverage"]
    assert low_cov["coverage_assessed"] is True
    assert low_cov["drugs"]["rifampicin"]["assessable"] is False
    assert "rpoB1" in low_cov["drugs"]["rifampicin"]["inadequate_loci"]
    assert low_cov["drugs"]["isoniazid"]["assessable"] is True

    nd_cov = extracted["ND01"]["coverage"]
    assert nd_cov["coverage_assessed"] is False
    assert "ND" in nd_cov["reason"]
    assert extracted["ND01"]["lineage"]["lineage"] == "unknown"
