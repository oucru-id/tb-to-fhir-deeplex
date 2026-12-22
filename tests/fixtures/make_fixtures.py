#!/usr/bin/env python3
"""Generate deterministic synthetic Deeplex Myc-TB .xlsx fixtures (requires openpyxl only when regenerating)."""

from pathlib import Path
import openpyxl

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "tests" / "data"

TARGET_SPECS = [
    ("RIF", "rpoB1"), ("RIF", "rpoB2"),
    ("INH", "katG"), ("INH", "ahpC"),
    ("INH-ETH", "inhA"), ("INH-ETH", "fabG1"),
    ("PZA", "pncA"),
    ("EMB", "embB"),
    ("SM", "gidB"), ("SM", "rpsL"),
    ("FQ", "gyrA"), ("FQ", "gyrB"),
    ("KAN", "eis"),
    ("AMI-KAN-SM", "rrs1"), ("AMI-KAN-SM", "rrs2"),
    ("CAP", "tlyA"),
    ("ETH", "ethA"),
    ("LIN", "rplC"), ("LIN", "rrl"),
    ("BDQ-CFZ", "rv0678"),
]

RESISTOTYPE_DRUGS = ["RIF", "INH", "PZA", "EMB", "SM", "FQ", "KAN", "AMI", "CAP", "ETH", "LIN", "BDQ", "CFZ"]


def _write_variant_sheet(ws, samples, sheet_key, leading_index=False):
    offset = 1 if leading_index else 0
    # Row 1, Row 2, Row 3 headers matching real Deeplex Myc-TB exports
    ws.cell(1, 1 + offset, "Sample ID")
    ws.cell(1, 2 + offset, "Sequencing result acceptability")
    ws.cell(1, 3 + offset, "Composite target coverage breadth %")
    ws.cell(1, 4 + offset, "Average coverage depth (x)")
    ws.cell(1, 5 + offset, "Species best match (main population (%)/min population (%))")
    ws.cell(1, 6 + offset, "Resistotype")

    for i, d in enumerate(RESISTOTYPE_DRUGS):
        ws.cell(2, 6 + offset + i, d)

    col = 6 + offset + len(RESISTOTYPE_DRUGS)
    target_col_map = {}
    for drug_hdr, target in TARGET_SPECS:
        ws.cell(1, col, drug_hdr)
        ws.cell(2, col, target)
        ws.cell(3, col, "Codon change (%)")
        ws.cell(3, col + 1, "Amino Acid change")
        ws.cell(3, col + 2, "Confidence")
        ws.cell(3, col + 3, "Resistance level")
        target_col_map[target] = col
        col += 4

    spoligo_col = col
    ws.cell(1, spoligo_col, "Spoligotype")
    ws.cell(2, spoligo_col, "Binary")
    ws.cell(2, spoligo_col + 1, "octal")
    ws.cell(2, spoligo_col + 2, "SIT")
    ws.cell(2, spoligo_col + 3, "SIT occurrences in SIT DB")
    lineage_col = spoligo_col + 4
    ws.cell(1, lineage_col, "SNP-based lineage\n(main (%)/min (%) if mixed)")
    mixed_col = lineage_col + 1
    ws.cell(1, mixed_col, "Potential\nmixed infection")

    for idx, sample in enumerate(samples, start=1):
        r = 3 + idx
        if leading_index:
            ws.cell(r, 1, idx)
        ws.cell(r, 1 + offset, sample["id"])
        ws.cell(r, 2 + offset, sample["acceptability"])
        ws.cell(r, 3 + offset, sample["comp_breadth"])
        ws.cell(r, 4 + offset, sample["avg_depth"])
        ws.cell(r, 5 + offset, sample["species"])

        for i, d in enumerate(RESISTOTYPE_DRUGS):
            ws.cell(r, 6 + offset + i, sample.get("resistotype", {}).get(d, 0))

        sheet_vars = sample.get(sheet_key, {})
        default_codon = "" if sample["acceptability"] in ("ND", "NTM") else ("wt*" if sheet_key != "phylo" else "")
        for _drug_hdr, target in TARGET_SPECS:
            c = target_col_map[target]
            if target in sheet_vars:
                codon, aa, conf, lvl = sheet_vars[target]
                ws.cell(r, c, codon)
                ws.cell(r, c + 1, aa)
                ws.cell(r, c + 2, conf)
                ws.cell(r, c + 3, lvl)
            else:
                ws.cell(r, c, default_codon)
                ws.cell(r, c + 1, "")
                ws.cell(r, c + 2, "")
                ws.cell(r, c + 3, "")

        sp = sample.get("spoligo", {})
        ws.cell(r, spoligo_col, sp.get("binary", ""))
        ws.cell(r, spoligo_col + 1, sp.get("octal", ""))
        ws.cell(r, spoligo_col + 2, sp.get("sit", ""))
        ws.cell(r, spoligo_col + 3, sp.get("occ", ""))
        ws.cell(r, lineage_col, sample.get("lineage", ""))
        ws.cell(r, mixed_col, sample.get("mixed", "n/a"))


def _write_metrics_sheet(ws, samples):
    ws.cell(1, 1, "Sample ID")
    ws.cell(1, 2, "Sequencing result acceptability")
    col = 3
    for drug_hdr, target in TARGET_SPECS:
        ws.cell(1, col, drug_hdr)
        ws.cell(2, col, target)
        ws.cell(3, col, "Mean Depth")
        ws.cell(3, col + 1, "Coverage Breadth")
        col += 2

    for idx, sample in enumerate(samples, start=1):
        r = 3 + idx
        ws.cell(r, 1, sample["id"])
        ws.cell(r, 2, sample["acceptability"])
        overrides = sample.get("metrics", {})
        col = 3
        for _drug_hdr, target in TARGET_SPECS:
            if sample["acceptability"] in ("ND", "NTM"):
                d_val, b_val = "0.0", "0.0"
            else:
                d_val, b_val = overrides.get(target, ("1500.0", "100.0"))
            ws.cell(r, col, d_val)
            ws.cell(r, col + 1, b_val)
            col += 2


def build_synthetic_workbook(out_path):
    samples = [
        {
            "id": "RR01",
            "acceptability": "+++",
            "comp_breadth": 99.99,
            "avg_depth": 4500.0,
            "species": "Mycobacterium tuberculosis complex",
            "resistotype": {"RIF": 1},
            "lineage": "Lineage 2 (M. tuberculosis) : 20.15% Lineage 2.2.1 (M. tuberculosis) : 79.85%",
            "mixed": "Yes",
            "spoligo": {"binary": "0000000000000000000000000000000000111111111", "octal": "000000000003771", "sit": "1", "occ": "5800"},
            "res": {
                "rpoB1": ("tcg450ttg\n(99.900)", "S450L", "Associated with resistance", "Resistant"),
            },
            "unchar": {
                "ethA": ("agc266agg\n(79.850)", "S266R", "Uncertain significance", "Expert consultation advised"),
            },
            "phylo": {
                "gidB": ("gaa92gac\n(99.930)|gca205gcg\n(99.940)", "E92D|A205A", "n/a|n/a", "Susceptible|Susceptible"),
                "gyrA": ("agc95acc\n(100.000)", "S95T", "n/a", "Susceptible"),
                "ethA": ("agc266agg\n(79.850)", "S266R", "n/a", "Susceptible"),
            },
        },
        {
            "id": "MDR01",
            "acceptability": "++",
            "comp_breadth": 99.95,
            "avg_depth": 2800.0,
            "species": "Mycobacterium tuberculosis complex",
            "resistotype": {"RIF": 1, "INH": 1, "ETH": 1},
            "lineage": "Lineage 1.2.2 (M. tuberculosis)",
            "mixed": "n/a",
            "spoligo": {"octal": "777737777413731", "sit": "349"},
            "res": {
                "rpoB1": ("tcg450ttg\n(18.690)", "S450L", "Associated with resistance", "Resistant"),
                "ahpC": ("g-48a\n(3.400)", "n/a", "n/a", "Resistant"),
                "fabG1": ("c-15t\n(99.890)|c-15t\n(99.890)", "n/a|n/a",
                          "Associated with resistance|Associated with resistance", "Resistant|Low"),
                "rpsL": ("uncharact.", "", "", ""),
            },
            "unchar": {
                "rpsL": ("gtg93gcg\n(99.830)", "V93A", "n/a", "Expert consultation advised"),
            },
            "phylo": {
                "tlyA": ("cta11ctg\n(100.000)", "L11L", "n/a", "Susceptible"),
            },
        },
        {
            "id": "XDR01",
            "acceptability": "+++",
            "comp_breadth": 99.98,
            "avg_depth": 3200.0,
            "species": "Mycobacterium tuberculosis complex",
            "resistotype": {"RIF": 1, "INH": 1, "FQ": 1, "BDQ": 1, "CFZ": 1},
            "lineage": "Lineage 4.1 (M. tuberculosis)",
            "mixed": "n/a",
            "res": {
                "rpoB1": ("cac445gac\n(99.100)", "H445D", "Associated with resistance", "Resistant"),
                "katG": ("agc315acc\n(99.500)", "S315T", "Associated with resistance", "High"),
                "gyrA": ("gac94ggc\n(98.700)", "D94G", "Associated with resistance", "Resistant"),
                "rv0678": ("insG\n(97.500)", "frameshift", "Associated with resistance - Interim", "Resistant"),
            },
            "unchar": {},
            "phylo": {},
        },
        {
            "id": "HR01",
            "acceptability": "++",
            "comp_breadth": 99.92,
            "avg_depth": 2400.0,
            "species": "Mycobacterium tuberculosis complex",
            "resistotype": {"INH": 1},
            "lineage": "Lineage 3 (M. tuberculosis)",
            "mixed": "n/a",
            "res": {
                "katG": ("agc315acc\n(99.400)", "S315T", "Associated with resistance", "High"),
            },
            "unchar": {},
            "phylo": {},
        },
        {
            "id": "PAN01",
            "acceptability": "+++",
            "comp_breadth": 100.0,
            "avg_depth": 5000.0,
            "species": "Mycobacterium tuberculosis complex",
            "resistotype": {},
            "lineage": "Lineage 2 (M. tuberculosis)",
            "mixed": "n/a",
            "res": {},
            "unchar": {},
            "phylo": {},
        },
        {
            "id": "LOWCOV01",
            "acceptability": "-",
            "comp_breadth": 88.5,
            "avg_depth": 450.0,
            "species": "Mycobacterium tuberculosis complex",
            "resistotype": {"INH": 1},
            "lineage": "Lineage 2 (M. tuberculosis)",
            "mixed": "n/a",
            "res": {
                "rpoB1": ("low coverage", "", "", ""),
                "katG": ("agc315acc\n(99.200)", "S315T", "Associated with resistance", "High"),
            },
            "unchar": {},
            "phylo": {},
            "metrics": {
                "rpoB1": ("4.2", "60.0"),
            },
        },
        {
            "id": "ND01",
            "acceptability": "ND",
            "comp_breadth": 0.0,
            "avg_depth": 0.0,
            "species": "",
            "resistotype": {},
            "lineage": "",
            "mixed": "n/a",
            "res": {},
            "unchar": {},
            "phylo": {},
        },
        {
            "id": "TB_001",
            "acceptability": "+",
            "comp_breadth": 99.90,
            "avg_depth": 1800.0,
            "species": "Mycobacterium tuberculosis complex",
            "resistotype": {"RIF": 1},
            "lineage": "Other than 4.9",
            "mixed": "n/a",
            "res": {
                "rpoB1": ("cac445gac\n(98.500)", "H445D", "Associated with resistance", "Resistant"),
            },
            "unchar": {},
            "phylo": {
                "rpoB1": ("cac445cat\n(81.170)", "H445H", "Not associated with resistance", "Susceptible"),
            },
        },
    ]

    wb = openpyxl.Workbook()
    ws0 = wb.active
    ws0.title = "Contents"
    ws0.cell(2, 2, "#Tab")
    ws0.cell(3, 2, 1)
    ws0.cell(3, 3, "Drug resistance variants")

    ws_res = wb.create_sheet("Drug resistance variants")
    _write_variant_sheet(ws_res, samples, "res", leading_index=True)

    ws_unc = wb.create_sheet("Uncharacterised variants")
    _write_variant_sheet(ws_unc, samples, "unchar", leading_index=False)

    ws_phy = wb.create_sheet("Phylo_Syn variants")
    _write_variant_sheet(ws_phy, samples, "phylo", leading_index=False)

    ws_met = wb.create_sheet("Metrics")
    _write_metrics_sheet(ws_met, samples)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)


def build_stub_workbook(out_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Drug resistance variants"
    ws.cell(1, 1, "Sample ID")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)


def main():
    build_synthetic_workbook(DATA_DIR / "deeplex_synthetic.xlsx")
    build_stub_workbook(DATA_DIR / "deeplex_stub.xlsx")
    print(f"Wrote synthetic Deeplex workbooks in {DATA_DIR}")


if __name__ == "__main__":
    main()
