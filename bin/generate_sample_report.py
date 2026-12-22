#!/usr/bin/env python3
"""Generate human-readable per-sample summary report for Deeplex Myc-TB results."""

import argparse
import json
import os
import sys

from tbfhir_common import now


def load_json(path):
    if not path or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def generate_summary_report(sample_id, variants_data, lineage_info, coverage_info, output_dir):
    os.makedirs(output_dir, exist_ok=True)
    output_file = os.path.join(output_dir, f"{sample_id}.summary_report.txt")

    variants = variants_data.get("variants", [])
    resistant_drugs = variants_data.get("resistant_drugs", [])

    who_g1 = []
    who_g2 = []
    deeplex_other_r = []
    uncertain = []
    not_assoc = []

    for v in variants:
        for p in v.get("drug_pairs", []):
            finding = {**v, **p}
            grade = (p.get("who_grade") or "").strip().lower()
            if grade == "assoc w r":
                who_g1.append(finding)
            elif grade == "assoc w r - interim":
                who_g2.append(finding)
            elif p.get("is_resistant"):
                deeplex_other_r.append(finding)
            elif grade == "uncertain significance":
                uncertain.append(finding)
            elif grade.startswith("not assoc w r"):
                not_assoc.append(finding)

    with open(output_file, "w", encoding="utf-8") as f:
        f.write("=" * 80 + "\n")
        f.write(f"TB DEEPLEX MYC-TB GENOMIC ANALYSIS SUMMARY REPORT - {sample_id}\n")
        f.write("=" * 80 + "\n")
        f.write(f"Generated: {now().strftime('%Y-%m-%d %H:%M:%S UTC')}\n")
        f.write(f"Source workbook: {variants_data.get('source_file', 'unknown')}\n")
        f.write(f"Resistance calling mode: {variants_data.get('resistance_calling', 'who_and_deeplex')}\n\n")

        f.write("SEQUENCING QC & LINEAGE:\n")
        f.write("=" * 50 + "\n")
        if lineage_info:
            f.write(f"Species best match: {lineage_info.get('species') or 'Unknown'}\n")
            f.write(f"Sequencing acceptability: {lineage_info.get('acceptability') or 'Unknown'}\n")
            if lineage_info.get("composite_coverage_breadth_pct") is not None:
                f.write(f"Composite target coverage breadth: {lineage_info['composite_coverage_breadth_pct']:.2f}%\n")
            if lineage_info.get("average_coverage_depth") is not None:
                f.write(f"Average coverage depth: {lineage_info['average_coverage_depth']:.1f}x\n")
            f.write(f"Primary lineage: {lineage_info.get('lineage', 'unknown')}\n")
            f.write(f"Potential mixed infection: {'Yes' if lineage_info.get('mixed_infection') else 'No'}\n")
            if lineage_info.get("populations"):
                pops = ", ".join(
                    f"{p['lineage']} ({p['percent']:.2f}%)" if p.get("percent") is not None else p["lineage"]
                    for p in lineage_info["populations"]
                )
                f.write(f"Lineage populations: {pops}\n")
            sp = lineage_info.get("spoligotype") or {}
            if sp:
                f.write(f"Spoligotype: octal={sp.get('octal', 'n/a')}, SIT={sp.get('sit', 'n/a')}\n")
        else:
            f.write("Lineage / QC info: Not provided\n")

        f.write("\nTARGET COVERAGE & DRUG ASSESSABILITY:\n")
        f.write("=" * 50 + "\n")
        if coverage_info and coverage_info.get("coverage_assessed"):
            drugs = coverage_info.get("drugs", {})
            assessable = sorted(d for d, info in drugs.items() if info.get("assessable"))
            not_assessable = sorted(d for d, info in drugs.items() if not info.get("assessable"))
            f.write(
                f"Thresholds: mean depth >= {coverage_info.get('min_depth')}x, "
                f"breadth >= {coverage_info.get('min_breadth', 0):.0%}\n"
            )
            f.write(f"Assessable drugs ({len(assessable)}): {', '.join(assessable) or 'none'}\n")
            f.write(f"Non-assessable drugs ({len(not_assessable)}): {', '.join(not_assessable) or 'none'}\n")
        else:
            reason = (coverage_info or {}).get("reason", "no coverage data")
            f.write(f"Coverage NOT assessed: {reason}\n")

        f.write("\nRESISTANCE ANALYSIS:\n")
        f.write("=" * 50 + "\n")
        f.write(f"Total unique variants: {len(variants)}\n")
        f.write(f"WHO Group 1 (Assoc w R) pairs: {len(who_g1)}\n")
        f.write(f"WHO Group 2 (Assoc w R - Interim) pairs: {len(who_g2)}\n")
        f.write(f"Deeplex non-WHO Tab-1 resistance pairs: {len(deeplex_other_r)}\n")
        f.write(f"WHO Group 3 (Uncertain significance) pairs: {len(uncertain)}\n")
        f.write(f"WHO Groups 4-5 (Not assoc w R) pairs: {len(not_assoc)}\n\n")

        def write_section(title, items):
            if not items:
                return
            f.write(f"{title}\n")
            f.write("-" * 60 + "\n")
            by_drug = {}
            for item in items:
                by_drug.setdefault(item["drug"], []).append(item)
            for drug, rows in sorted(by_drug.items()):
                f.write(f"  DRUG: {drug.upper()}\n")
                for row in rows:
                    aa = f" ({row['amino_acid']})" if row.get("amino_acid") else ""
                    af = f", AF={row['allele_fraction'] * 100:.2f}%" if row.get("allele_fraction") is not None else ""
                    lvl = f", level={row['resistance_level']}" if row.get("resistance_level") else ""
                    f.write(f"    - {row['gene']} [{row['amplicon_target']}]: {row['codon_change']}{aa}{af}{lvl}\n")
            f.write("\n")

        write_section("CONFIRMED RESISTANCE (WHO Group 1: Assoc w R):", who_g1)
        write_section("INTERIM RESISTANCE (WHO Group 2: Assoc w R - Interim):", who_g2)
        write_section("DEEPLEX TAB-1 RESISTANCE (Non-WHO-graded):", deeplex_other_r)
        write_section("UNCERTAIN SIGNIFICANCE (WHO Group 3):", uncertain)

        f.write("CLINICAL SUMMARY:\n")
        f.write("=" * 30 + "\n")
        if resistant_drugs:
            f.write(f"Drug resistance: DETECTED ({', '.join(sorted(resistant_drugs))})\n")
            f.write("Clinical action: REQUIRED\n")
        else:
            f.write("Drug resistance: NO RESISTANCE-ASSOCIATED MUTATION DETECTED\n")
            f.write(
                "Note: untargeted drugs (delamanid, pretomanid, cycloserine) and inadequately\n"
                "      covered targets are reported Indeterminate, not susceptible.\n"
            )
        f.write("\n" + "=" * 80 + "\n")
        f.write("END OF SUMMARY REPORT\n")
        f.write("=" * 80 + "\n")

    return output_file


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--variants_json", required=True)
    p.add_argument("--sample_id", required=True)
    p.add_argument("--lineage_json")
    p.add_argument("--coverage_json")
    p.add_argument("--output_dir", default=".")
    args = p.parse_args(argv)

    variants_data = load_json(args.variants_json)
    if variants_data is None:
        sys.exit(f"ERROR: variants JSON not found: {args.variants_json}")
    lineage_info = load_json(args.lineage_json)
    coverage_info = load_json(args.coverage_json)
    generate_summary_report(args.sample_id, variants_data, lineage_info, coverage_info, args.output_dir)


if __name__ == "__main__":
    main()
