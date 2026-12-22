#!/usr/bin/env python3
"""Extract per-sample variants, lineage/spoligotype, and target coverage from a Deeplex Myc-TB
Excel workbook (.xlsx) into structured JSON files aligned with TBtoFHIR.
"""

import argparse
import json
import os
import re
import sys
from collections import defaultdict

from tbfhir_common import NIK_LIKE_RE, SAMPLE_ID_RE, fhir_id, sanitize_id
from tbfhir_terminology import (
    DEEPLEX_UNTARGETED_DRUGS,
    canonical_deeplex_gene,
    expand_deeplex_drugs,
    get_drug_panel_config,
    is_who_resistance_grade,
    normalize_who_grade,
    parse_deeplex_drug_tokens,
)
from xlsx_reader import XlsxError, open_xlsx

VARIANT_SHEETS = (
    ("Drug resistance variants", "resistance", 3),
    ("Uncharacterised variants", "uncharacterised", 2),
    ("Phylo_Syn variants", "phylo_syn", 1),
)

IGNORED_CODON_TOKENS = {
    "", "nan", "none", "wt", "wt*", "uncharact.", "uncharact",
    "low coverage", "nd", "ntm", "susceptible", "n/a", "-",
}

RESISTANT_LEVELS = {"resistant", "high", "moderate", "low", "resistance"}
LEGACY_RESISTANT_CONFIDENCES = {"high", "moderate", "low"}

_CODON_AF_RE = re.compile(r"^(.*?)\s*\(\s*(\d+(?:\.\d+)?)\s*%?\s*\)\s*$", re.DOTALL)
_AA_SUB_RE = re.compile(r"^([A-Za-z])(\d+)([A-Za-z\*])$")
_PROMOTER_RE = re.compile(r"^[acgtACGT]-\d+[acgtACGT]$")
_LINEAGE_MIX_RE = re.compile(
    r"(Lineage\s+[0-9A-Za-z.]+)\s*(?:\(([^)]*)\))?\s*:\s*(\d+(?:\.\d+)?)\s*%",
    re.IGNORECASE,
)
_LINEAGE_SINGLE_RE = re.compile(
    r"^(Lineage\s+[0-9A-Za-z.]+)\s*(?:\(([^)]*)\))?$",
    re.IGNORECASE,
)


def _str(val):
    if val is None:
        return ""
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    text = str(val).strip()
    if text.endswith(".0") and text[:-2].lstrip("-").isdigit():
        return text[:-2]
    return text


def _float_or_none(val):
    if val is None or val == "":
        return None
    try:
        return float(str(val).strip().rstrip("%"))
    except ValueError:
        return None


def _ffill(row):
    out = []
    last = ""
    for item in row:
        text = _str(item)
        if text:
            last = text
        out.append(last)
    return out


def _find_header_col(row, predicate):
    for idx, val in enumerate(row):
        text = _str(val)
        if text and predicate(text.lower()):
            return idx
    return -1


def parse_codon_and_af(raw_text):
    """Split a Deeplex codon cell entry like 'tcg450ttg\\n(18.690)' into (codon, allele_fraction)."""
    text = str(raw_text or "").strip()
    if not text:
        return "", None
    match = _CODON_AF_RE.match(text)
    if not match:
        cleaned = re.sub(r"\s*\n?\(.*?\)", "", text).strip()
        return cleaned, None
    codon = match.group(1).strip()
    pct = float(match.group(2))
    af = round(pct / 100.0, 6) if pct > 1.0 else round(pct, 6)
    af = max(0.0, min(1.0, af))
    return codon, af


def infer_effect(codon_change, amino_acid):
    aa = str(amino_acid or "").strip()
    codon = str(codon_change or "").strip()
    aa_low = aa.lower()
    if "frameshift" in aa_low:
        return "frameshift_variant"
    clean_aa = aa[2:] if aa_low.startswith("p.") else aa
    match = _AA_SUB_RE.match(clean_aa)
    if match:
        ref_aa, _pos, alt_aa = match.groups()
        if alt_aa == "*":
            return "stop_gained"
        if ref_aa.upper() == alt_aa.upper():
            return "synonymous_variant"
        return "missense_variant"
    if _PROMOTER_RE.match(codon):
        return "upstream_gene_variant"
    return None


def normalize_lineage_code(raw_name):
    """Convert Deeplex lineage label to a valid FHIR code token (no whitespace)."""
    text = str(raw_name or "").strip()
    if not text or text.lower() in ("n/a", "na", "nan", "nd", "ntm", "-", "unknown"):
        return "unknown"
    match = re.match(r"^lineage\s+([0-9A-Za-z.]+)$", text, re.IGNORECASE)
    if match:
        return f"lineage{match.group(1)}"
    token = re.sub(r"\s+", "-", text.lower())
    token = re.sub(r"[^a-z0-9._-]", "", token)
    return token or "unknown"


def parse_lineage_info(sample_id, raw_lineage, mixed_raw, species_raw, acceptability,
                       spoligotype, composite_breadth, average_depth):
    raw = _str(raw_lineage)
    species = _str(species_raw) or None
    acc = _str(acceptability) or None
    mixed_text = _str(mixed_raw).lower()
    mixed_flag = mixed_text in ("yes", "true", "1")

    if acc and acc.upper() in ("ND", "NTM"):
        return {
            "sample_id": sample_id,
            "lineage": "unknown",
            "display": None,
            "species": species,
            "acceptability": acc,
            "mixed_infection": False,
            "populations": [],
            "spoligotype": spoligotype or None,
            "composite_coverage_breadth_pct": composite_breadth,
            "average_coverage_depth": average_depth,
            "raw_lineage": raw or None,
        }

    populations = []
    if raw:
        mix_matches = _LINEAGE_MIX_RE.findall(raw)
        if mix_matches:
            for lin_label, sp_label, pct_str in mix_matches:
                pct = float(pct_str)
                populations.append({
                    "lineage": normalize_lineage_code(lin_label),
                    "label": lin_label.strip(),
                    "species": sp_label.strip() if sp_label else species,
                    "fraction": round(pct / 100.0, 4),
                    "percent": round(pct, 2),
                })
            populations.sort(key=lambda item: (-item["percent"], item["lineage"]))
            if len(populations) > 1:
                mixed_flag = True
        else:
            single = _LINEAGE_SINGLE_RE.match(raw)
            if single:
                lin_label, sp_label = single.groups()
                populations.append({
                    "lineage": normalize_lineage_code(lin_label),
                    "label": lin_label.strip(),
                    "species": sp_label.strip() if sp_label else species,
                    "fraction": 1.0,
                    "percent": 100.0,
                })
            else:
                code = normalize_lineage_code(raw)
                if code != "unknown":
                    populations.append({
                        "lineage": code,
                        "label": raw,
                        "species": species,
                        "fraction": None,
                        "percent": None,
                    })

    primary = populations[0] if populations else None
    lineage_code = primary["lineage"] if primary else "unknown"
    display = primary["label"] if primary else None
    if primary and primary.get("species") and not species:
        species = primary["species"]

    return {
        "sample_id": sample_id,
        "lineage": lineage_code,
        "display": display,
        "species": species,
        "acceptability": acc,
        "mixed_infection": bool(mixed_flag),
        "populations": populations,
        "spoligotype": spoligotype or None,
        "composite_coverage_breadth_pct": composite_breadth,
        "average_coverage_depth": average_depth,
        "raw_lineage": raw or None,
    }


def _split_pipe(raw):
    text = _str(raw)
    if not text:
        return []
    return [part.strip() for part in text.split("|")]


def _pick_pipe(parts, index):
    if not parts:
        return ""
    if index < len(parts):
        return parts[index]
    return parts[-1]


def _is_pair_resistant(var_type, who_grade, raw_conf, res_level, mode):
    if is_who_resistance_grade(who_grade):
        return True
    if mode != "who_and_deeplex":
        return False
    if var_type != "resistance":
        return False
    if who_grade in ("Not assoc w R", "Not assoc w R - Interim", "Uncertain significance"):
        return False
    level_low = str(res_level or "").strip().lower()
    conf_low = str(raw_conf or "").strip().lower()
    return level_low in RESISTANT_LEVELS or conf_low in LEGACY_RESISTANT_CONFIDENCES


def parse_metrics_sheet(wb):
    """Parse the Deeplex Metrics sheet into per-sample target metrics and target->drug map."""
    if "Metrics" not in wb.sheet_names:
        return {}, {}, {}

    rows = wb.read_sheet("Metrics")
    if len(rows) < 4:
        return {}, {}, {}

    header_drug = _ffill(rows[0])
    header_target = _ffill(rows[1])
    header_metric = [_str(c).lower() for c in rows[2]]

    sid_col = _find_header_col(rows[0], lambda s: "sample id" in s)
    if sid_col < 0:
        sid_col = 0
    acc_col = _find_header_col(rows[0], lambda s: "acceptability" in s)

    target_cols = {}
    target_drugs = {}
    for col_idx, metric_name in enumerate(header_metric):
        if not metric_name:
            continue
        target = header_target[col_idx] if col_idx < len(header_target) else ""
        if not target:
            continue
        drug_hdr = header_drug[col_idx] if col_idx < len(header_drug) else ""
        drugs = expand_deeplex_drugs(drug_hdr)
        if drugs:
            target_drugs[target] = drugs
        entry = target_cols.setdefault(target, {})
        if "depth" in metric_name:
            entry["depth_col"] = col_idx
        elif "breadth" in metric_name:
            entry["breadth_col"] = col_idx

    sample_metrics = {}
    sample_acc = {}
    for row in rows[3:]:
        if sid_col >= len(row):
            continue
        sample_id = _str(row[sid_col])
        if not sample_id or sample_id.lower() == "nan":
            continue
        if acc_col >= 0 and acc_col < len(row):
            acc = _str(row[acc_col])
            if acc:
                sample_acc[sample_id] = acc
        targets = {}
        for target, cols in target_cols.items():
            d_col = cols.get("depth_col")
            b_col = cols.get("breadth_col")
            mean_depth = _float_or_none(row[d_col]) if (d_col is not None and d_col < len(row)) else None
            breadth_pct = _float_or_none(row[b_col]) if (b_col is not None and b_col < len(row)) else None
            breadth = round(breadth_pct / 100.0, 6) if breadth_pct is not None else None
            targets[target] = {
                "gene": canonical_deeplex_gene(target),
                "mean_depth": round(mean_depth, 2) if mean_depth is not None else None,
                "breadth_pct": round(breadth_pct, 2) if breadth_pct is not None else None,
                "breadth": breadth,
                "drugs": list(target_drugs.get(target, [])),
            }
        sample_metrics[sample_id] = targets

    return sample_metrics, target_drugs, sample_acc


def build_coverage_summary(sample_id, targets_metrics, low_cov_targets, acceptability, species,
                           target_drugs_map, min_depth, min_breadth, has_metrics_sheet):
    acc = (acceptability or "").strip()
    acc_upper = acc.upper()
    panel_drugs = [key for key, _code, _disp in get_drug_panel_config()]

    if acc_upper == "ND":
        return {
            "sample_id": sample_id,
            "coverage_assessed": False,
            "reason": "Mycobacteria not detected (Sequencing result acceptability: ND)",
            "acceptability": acc,
            "species": species,
            "min_depth": min_depth,
            "min_breadth": min_breadth,
            "targets": {},
            "genes": {},
            "drugs": {},
        }
    if acc_upper == "NTM":
        return {
            "sample_id": sample_id,
            "coverage_assessed": False,
            "reason": "Nontuberculous mycobacteria detected (Sequencing result acceptability: NTM)",
            "acceptability": acc,
            "species": species,
            "min_depth": min_depth,
            "min_breadth": min_breadth,
            "targets": {},
            "genes": {},
            "drugs": {},
        }
    if not has_metrics_sheet or not targets_metrics:
        return {
            "sample_id": sample_id,
            "coverage_assessed": False,
            "reason": "Metrics sheet missing or has no target coverage row for this sample",
            "acceptability": acc or None,
            "species": species,
            "min_depth": min_depth,
            "min_breadth": min_breadth,
            "targets": {},
            "genes": {},
            "drugs": {},
        }

    targets_out = {}
    genes_out = {}
    drug_to_targets = defaultdict(list)

    for target, info in sorted(targets_metrics.items()):
        mean_depth = info.get("mean_depth")
        breadth = info.get("breadth")
        low_cov = target in low_cov_targets
        has_values = (mean_depth is not None) and (breadth is not None)
        adequate = bool(
            has_values
            and not low_cov
            and mean_depth >= min_depth
            and breadth >= min_breadth
        )
        drugs = list(info.get("drugs") or target_drugs_map.get(target, []))
        for drug in drugs:
            if target not in drug_to_targets[drug]:
                drug_to_targets[drug].append(target)

        rec = {
            "target": target,
            "gene": info["gene"],
            "mean_depth": mean_depth if mean_depth is not None else 0.0,
            "breadth": round(breadth, 4) if breadth is not None else 0.0,
            "breadth_pct": info.get("breadth_pct") if info.get("breadth_pct") is not None else 0.0,
            f"breadth_at_{min_depth}x": round(breadth, 4) if breadth is not None else 0.0,
            "low_coverage_flag": low_cov,
            "adequate": adequate,
            "drugs": sorted(drugs),
        }
        targets_out[target] = rec
        # Keep `genes` keyed by target amplicon (matches Deeplex regions) for tbfhir_genomic parity
        genes_out[target] = rec

    drugs_out = {}
    for drug in panel_drugs:
        if drug in DEEPLEX_UNTARGETED_DRUGS:
            drugs_out[drug] = {
                "loci": [],
                "gating_loci": [],
                "assessable": False,
                "inadequate_loci": [],
                "loci_without_coverage_data": [],
                "reason": "not targeted by the Deeplex Myc-TB assay panel; phenotypic DST or WGS is required",
            }
            continue
        loci = sorted(drug_to_targets.get(drug, []))
        if not loci:
            drugs_out[drug] = {
                "loci": [],
                "gating_loci": [],
                "assessable": False,
                "inadequate_loci": [],
                "loci_without_coverage_data": [],
                "reason": "drug targets not present in the Deeplex Metrics sheet",
            }
            continue
        inadequate = sorted(loc for loc in loci if not targets_out[loc]["adequate"])
        drugs_out[drug] = {
            "loci": loci,
            "gating_loci": loci,
            "assessable": not inadequate,
            "inadequate_loci": inadequate,
            "loci_without_coverage_data": [],
        }

    return {
        "sample_id": sample_id,
        "coverage_assessed": True,
        "acceptability": acc or None,
        "species": species,
        "min_depth": min_depth,
        "min_breadth": min_breadth,
        "gating": "all Deeplex Myc-TB amplicon targets for the drug (Metrics depth/breadth + low-coverage flag)",
        "targets": targets_out,
        "genes": genes_out,
        "drugs": drugs_out,
    }


def extract_workbook(input_path, resistance_calling="who_and_deeplex",
                     min_depth=10, min_breadth=0.95):
    wb = open_xlsx(input_path)
    present_variant_sheets = [s for s in VARIANT_SHEETS if s[0] in wb.sheet_names]
    if not present_variant_sheets:
        raise XlsxError(
            f"{input_path}: none of the expected Deeplex variant sheets found "
            f"(available: {', '.join(wb.sheet_names)})"
        )

    metrics_by_sample, target_drugs_from_metrics, acc_from_metrics = parse_metrics_sheet(wb)
    has_metrics_sheet = "Metrics" in wb.sheet_names

    samples = {}
    target_drugs_global = dict(target_drugs_from_metrics)

    def ensure_sample(sid):
        if sid not in samples:
            samples[sid] = {
                "sample_id": sid,
                "acceptability": None,
                "composite_breadth": None,
                "average_depth": None,
                "species": None,
                "raw_lineage": None,
                "mixed_raw": None,
                "spoligotype": {},
                "low_coverage_targets": set(),
                "variants_by_key": {},
                "variant_order": [],
            }
        return samples[sid]

    for sheet_name, var_type, priority in present_variant_sheets:
        rows = wb.read_sheet(sheet_name)
        if len(rows) < 4:
            continue

        row1 = rows[0]
        row2 = rows[1]
        row3 = rows[2]

        header_drug = _ffill(row1)
        header_target = _ffill(row2)
        header_sub = [_str(c).lower() for c in row3]

        sid_col = _find_header_col(row1, lambda s: "sample id" in s)
        if sid_col < 0:
            raise XlsxError(f"{input_path} [{sheet_name}]: 'Sample ID' column not found in header row 1")

        acc_col = _find_header_col(row1, lambda s: "acceptability" in s)
        breadth_col = _find_header_col(row1, lambda s: "composite target coverage breadth" in s)
        depth_col = _find_header_col(row1, lambda s: "average coverage depth" in s)
        species_col = _find_header_col(row1, lambda s: "species best match" in s)
        lineage_col = _find_header_col(row1, lambda s: "snp-based lineage" in s)
        mixed_col = _find_header_col(row1, lambda s: "mixed infection" in s)

        spoligo_cols = {}
        for idx, val in enumerate(row2):
            v_low = _str(val).lower()
            if v_low == "binary":
                spoligo_cols["binary"] = idx
            elif v_low == "octal":
                spoligo_cols["octal"] = idx
            elif v_low == "sit":
                spoligo_cols["sit"] = idx

        # Precompute variant 4-column blocks
        blocks = []
        for col_idx, sub in enumerate(header_sub):
            if "codon change" not in sub:
                continue
            target = header_target[col_idx] if col_idx < len(header_target) else ""
            drug_hdr = header_drug[col_idx] if col_idx < len(header_drug) else ""
            if target and drug_hdr and target not in target_drugs_global:
                drugs_list = expand_deeplex_drugs(drug_hdr)
                if drugs_list:
                    target_drugs_global[target] = drugs_list
            aa_col = conf_col = level_col = None
            for offset in range(1, 5):
                nxt = col_idx + offset
                if nxt >= len(header_sub):
                    break
                nxt_name = header_sub[nxt]
                if "codon change" in nxt_name:
                    break
                if "amino acid" in nxt_name:
                    aa_col = nxt
                elif "confidence" in nxt_name:
                    conf_col = nxt
                elif "resistance" in nxt_name:
                    level_col = nxt
            blocks.append({
                "codon_col": col_idx,
                "aa_col": aa_col,
                "conf_col": conf_col,
                "level_col": level_col,
                "target": target,
                "gene": canonical_deeplex_gene(target),
                "drug_hdr": drug_hdr,
                "drug_tokens": parse_deeplex_drug_tokens(drug_hdr),
            })

        seen_in_sheet = set()
        for row in rows[3:]:
            if sid_col >= len(row):
                continue
            sample_id = _str(row[sid_col])
            if not sample_id or sample_id.lower() == "nan":
                continue
            if sample_id in seen_in_sheet:
                raise XlsxError(f"{input_path} [{sheet_name}]: duplicate sample_id {sample_id!r}")
            seen_in_sheet.add(sample_id)

            s = ensure_sample(sample_id)
            if acc_col >= 0 and acc_col < len(row) and not s["acceptability"]:
                s["acceptability"] = _str(row[acc_col]) or None
            if breadth_col >= 0 and breadth_col < len(row) and s["composite_breadth"] is None:
                s["composite_breadth"] = _float_or_none(row[breadth_col])
            if depth_col >= 0 and depth_col < len(row) and s["average_depth"] is None:
                s["average_depth"] = _float_or_none(row[depth_col])
            if species_col >= 0 and species_col < len(row) and not s["species"]:
                s["species"] = _str(row[species_col]) or None
            if lineage_col >= 0 and lineage_col < len(row) and not s["raw_lineage"]:
                s["raw_lineage"] = _str(row[lineage_col]) or None
            if mixed_col >= 0 and mixed_col < len(row) and not s["mixed_raw"]:
                s["mixed_raw"] = _str(row[mixed_col]) or None
            if spoligo_cols and not s["spoligotype"]:
                sp = {}
                for k, cidx in spoligo_cols.items():
                    if cidx < len(row):
                        val = _str(row[cidx])
                        if val and val.lower() != "n/a":
                            sp[k] = val
                if sp:
                    s["spoligotype"] = sp

            for blk in blocks:
                cidx = blk["codon_col"]
                if cidx >= len(row):
                    continue
                codon_raw = _str(row[cidx])
                if not codon_raw:
                    continue
                if "low coverage" in codon_raw.lower():
                    s["low_coverage_targets"].add(blk["target"])
                    continue
                if codon_raw.lower() in IGNORED_CODON_TOKENS:
                    continue

                aa_raw = _str(row[blk["aa_col"]]) if (blk["aa_col"] is not None and blk["aa_col"] < len(row)) else ""
                conf_raw = _str(row[blk["conf_col"]]) if (blk["conf_col"] is not None and blk["conf_col"] < len(row)) else ""
                lvl_raw = _str(row[blk["level_col"]]) if (blk["level_col"] is not None and blk["level_col"] < len(row)) else ""

                codon_parts = _split_pipe(codon_raw)
                aa_parts = _split_pipe(aa_raw)
                conf_parts = _split_pipe(conf_raw)
                lvl_parts = _split_pipe(lvl_raw)

                # Group pipe entries by (codon_clean, aa_clean) to align multi-drug duplicates
                # (e.g. fabG1 under INH-ETH has 'c-15t|c-15t' with 'Resistant|Low').
                grouped = defaultdict(list)
                group_order = []
                for k, c_part in enumerate(codon_parts):
                    if "low coverage" in c_part.lower():
                        s["low_coverage_targets"].add(blk["target"])
                        continue
                    codon_clean, af = parse_codon_and_af(c_part)
                    if not codon_clean or codon_clean.lower() in IGNORED_CODON_TOKENS:
                        continue
                    aa_val = _pick_pipe(aa_parts, k)
                    if aa_val.lower() in ("nan", "n/a", "none", ""):
                        aa_val = ""
                    conf_val = _pick_pipe(conf_parts, k)
                    lvl_val = _pick_pipe(lvl_parts, k)
                    gkey = (codon_clean, aa_val)
                    if gkey not in grouped:
                        group_order.append(gkey)
                    grouped[gkey].append((af, conf_val, lvl_val))

                drug_tokens = blk["drug_tokens"]
                all_drugs = [d for grp in drug_tokens for d in grp]

                for codon_clean, aa_val in group_order:
                    entries = grouped[(codon_clean, aa_val)]
                    af = next((e[0] for e in entries if e[0] is not None), None)
                    pair_records = []

                    if len(entries) == len(drug_tokens) and len(drug_tokens) > 1:
                        # Positional alignment: entry j -> drug_tokens[j]
                        for tok_group, (_e_af, conf_val, lvl_val) in zip(drug_tokens, entries):
                            who_grade = normalize_who_grade(conf_val)
                            is_res = _is_pair_resistant(var_type, who_grade, conf_val, lvl_val, resistance_calling)
                            for drug in tok_group:
                                pair_records.append({
                                    "drug": drug,
                                    "who_grade": who_grade,
                                    "confidence_raw": conf_val or None,
                                    "resistance_level": lvl_val or None,
                                    "is_resistant": is_res,
                                    "source_category": var_type,
                                    "priority": priority,
                                })
                    else:
                        # Apply each entry across all drugs in header (deduped by drug below)
                        for _e_af, conf_val, lvl_val in entries:
                            who_grade = normalize_who_grade(conf_val)
                            is_res = _is_pair_resistant(var_type, who_grade, conf_val, lvl_val, resistance_calling)
                            for drug in (all_drugs or [blk["drug_hdr"].lower()]):
                                pair_records.append({
                                    "drug": drug,
                                    "who_grade": who_grade,
                                    "confidence_raw": conf_val or None,
                                    "resistance_level": lvl_val or None,
                                    "is_resistant": is_res,
                                    "source_category": var_type,
                                    "priority": priority,
                                })

                    vkey = (blk["gene"], codon_clean.lower())
                    existing = s["variants_by_key"].get(vkey)
                    if existing is None:
                        existing = {
                            "gene": blk["gene"],
                            "amplicon_target": blk["target"],
                            "codon_change": codon_clean,
                            "amino_acid": aa_val or None,
                            "allele_fraction": af,
                            "effect": infer_effect(codon_clean, aa_val),
                            "category": var_type,
                            "priority": priority,
                            "drug_pairs_map": {},
                        }
                        s["variants_by_key"][vkey] = existing
                        s["variant_order"].append(vkey)
                    else:
                        if priority > existing["priority"]:
                            existing["category"] = var_type
                            existing["priority"] = priority
                        if not existing["amino_acid"] and aa_val:
                            existing["amino_acid"] = aa_val
                            existing["effect"] = infer_effect(codon_clean, aa_val)
                        if existing["allele_fraction"] is None and af is not None:
                            existing["allele_fraction"] = af

                    for pr in pair_records:
                        drug = pr["drug"]
                        prev = existing["drug_pairs_map"].get(drug)
                        # Prefer higher-priority sheet (resistance > uncharacterised > phylo_syn)
                        if prev is None or pr["priority"] > prev["priority"]:
                            existing["drug_pairs_map"][drug] = pr

    # Include any samples present only in Metrics (e.g. ND samples if absent from variant sheets)
    for sid, acc in acc_from_metrics.items():
        if sid not in samples:
            s = ensure_sample(sid)
            s["acceptability"] = acc

    if not samples:
        raise XlsxError(f"{input_path}: no sample rows found")

    # Validate sample IDs and FHIR ID uniqueness
    seen_fhir = {}
    results = {}
    for sample_id, s in samples.items():
        if not SAMPLE_ID_RE.match(sample_id):
            raise XlsxError(
                f"{input_path}: invalid sample id {sample_id!r}; use 1-40 letters, digits, "
                f"'.', '_' or '-', starting with a letter or digit"
            )
        fid = fhir_id(sample_id)
        if fid in seen_fhir:
            raise XlsxError(
                f"{input_path}: sample ids {seen_fhir[fid]!r} and {sample_id!r} collide as "
                f"FHIR id {fid!r}; rename one"
            )
        seen_fhir[fid] = sample_id
        if NIK_LIKE_RE.match(sample_id):
            print(
                f"WARNING: sample id {sample_id!r} looks like a 16-digit national ID (NIK). "
                f"Sample ids appear in PHI-free genomic outputs; use a laboratory accession instead.",
                file=sys.stderr,
            )

        acceptability = s["acceptability"] or acc_from_metrics.get(sample_id)
        variants = []
        resistant_drugs = set()
        for vkey in s["variant_order"]:
            v = s["variants_by_key"][vkey]
            drug_pairs = []
            for drug in sorted(v["drug_pairs_map"]):
                pr = v["drug_pairs_map"][drug]
                if pr["is_resistant"]:
                    resistant_drugs.add(drug)
                drug_pairs.append({
                    "drug": pr["drug"],
                    "who_grade": pr["who_grade"],
                    "confidence_raw": pr["confidence_raw"],
                    "resistance_level": pr["resistance_level"],
                    "is_resistant": pr["is_resistant"],
                })
            variants.append({
                "gene": v["gene"],
                "amplicon_target": v["amplicon_target"],
                "codon_change": v["codon_change"],
                "amino_acid": v["amino_acid"],
                "allele_fraction": v["allele_fraction"],
                "effect": v["effect"],
                "category": v["category"],
                "drug_pairs": drug_pairs,
            })

        lineage_obj = parse_lineage_info(
            sample_id=sample_id,
            raw_lineage=s["raw_lineage"],
            mixed_raw=s["mixed_raw"],
            species_raw=s["species"],
            acceptability=acceptability,
            spoligotype=s["spoligotype"],
            composite_breadth=s["composite_breadth"],
            average_depth=s["average_depth"],
        )

        coverage_obj = build_coverage_summary(
            sample_id=sample_id,
            targets_metrics=metrics_by_sample.get(sample_id),
            low_cov_targets=s["low_coverage_targets"],
            acceptability=acceptability,
            species=s["species"],
            target_drugs_map=target_drugs_global,
            min_depth=min_depth,
            min_breadth=min_breadth,
            has_metrics_sheet=has_metrics_sheet,
        )

        variants_obj = {
            "sample_id": sample_id,
            "fhir_id": fid,
            "source_file": os.path.basename(input_path),
            "assay": "Deeplex Myc-TB",
            "resistance_calling": resistance_calling,
            "acceptability": acceptability,
            "species": s["species"],
            "resistant_drugs": sorted(resistant_drugs),
            "variants": variants,
        }

        results[sample_id] = {
            "sample_id": sample_id,
            "fhir_id": fid,
            "variants": variants_obj,
            "lineage": lineage_obj,
            "coverage": coverage_obj,
        }

    return results


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--input", required=True, help="Deeplex Myc-TB Excel workbook (.xlsx)")
    p.add_argument("--outdir", default=".", help="Output directory")
    p.add_argument(
        "--resistance_calling",
        default="who_and_deeplex",
        choices=["who_and_deeplex", "who_only"],
        help="who_and_deeplex (default): WHO Group 1-2 OR Tab-1 Deeplex Resistant/High/Moderate/Low; "
             "who_only: WHO Group 1-2 only",
    )
    p.add_argument("--coverage_min_depth", type=int, default=10,
                   help="Minimum target mean depth for susceptibility assessability")
    p.add_argument("--coverage_min_breadth", type=float, default=0.95,
                   help="Minimum target coverage breadth fraction (0..1) for assessability")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    try:
        extracted = extract_workbook(
            args.input,
            resistance_calling=args.resistance_calling,
            min_depth=args.coverage_min_depth,
            min_breadth=args.coverage_min_breadth,
        )
    except XlsxError as exc:
        sys.exit(f"ERROR: {exc}")

    var_dir = os.path.join(args.outdir, "variants")
    lin_dir = os.path.join(args.outdir, "lineage")
    cov_dir = os.path.join(args.outdir, "coverage")
    for d in (var_dir, lin_dir, cov_dir):
        os.makedirs(d, exist_ok=True)

    summary_rows = []
    for sample_id in sorted(extracted):
        rec = extracted[sample_id]
        with open(os.path.join(var_dir, f"{sample_id}.variants.json"), "w", encoding="utf-8") as fh:
            json.dump(rec["variants"], fh, indent=2, ensure_ascii=False)
        with open(os.path.join(lin_dir, f"{sample_id}.lineage.json"), "w", encoding="utf-8") as fh:
            json.dump(rec["lineage"], fh, indent=2, ensure_ascii=False)
        with open(os.path.join(cov_dir, f"{sample_id}.coverage.json"), "w", encoding="utf-8") as fh:
            json.dump(rec["coverage"], fh, indent=2, ensure_ascii=False)

        cov = rec["coverage"]
        assessable = sum(1 for d in cov.get("drugs", {}).values() if d.get("assessable"))
        summary_rows.append((
            sample_id,
            rec["fhir_id"],
            rec["variants"].get("acceptability") or "",
            str(len(rec["variants"]["variants"])),
            ",".join(rec["variants"]["resistant_drugs"]),
            rec["lineage"]["lineage"],
            "yes" if rec["lineage"]["mixed_infection"] else "no",
            str(assessable),
            os.path.basename(args.input),
        ))

    summary_path = os.path.join(args.outdir, "extraction_summary.tsv")
    with open(summary_path, "w", encoding="utf-8") as fh:
        fh.write("sample_id\tfhir_id\tacceptability\tvariants\tresistant_drugs\tlineage\tmixed_infection\tassessable_drugs\tsource_file\n")
        for row in summary_rows:
            fh.write("\t".join(row) + "\n")

    print(f"Extracted {len(extracted)} sample(s) from {os.path.basename(args.input)} "
          f"(resistance_calling={args.resistance_calling})")


if __name__ == "__main__":
    main()
