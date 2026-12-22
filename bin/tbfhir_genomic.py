#!/usr/bin/env python3
"""Build a PHI-free HL7 FHIR R4 Genomics Reporting Bundle (collection) for one Deeplex Myc-TB sample."""

import argparse
import base64
import json
import os
import sys

from tbfhir_common import (
    SOURCE_REPOSITORY,
    bundle_id,
    fhir_id,
    full_url,
    now_iso,
    point_references_at_entries,
    sanitize_id,
    today_compact,
    xhtml_text,
)
from tbfhir_profiles import (
    CS_LINEAGE,
    CS_LINEAGE_ATTRIBUTE,
    CS_OBSERVATION_CODE,
    CS_PIPELINE_PROPERTY,
    get_profile,
)
from tbfhir_resistance import classify_drug_resistance, extract_lineage_info
from tbfhir_terminology import (
    LOINC,
    REFERENCE_SEQUENCE,
    REFSEQ,
    SEQUENCE_ONTOLOGY,
    SNOMED,
    GeneMap,
    get_drug_panel_config,
    get_drug_snomed_mapping,
    get_effect_so_mapping,
)

CATEGORY_LAB = {
    "coding": [{
        "system": "http://terminology.hl7.org/CodeSystem/observation-category",
        "code": "laboratory",
        "display": "Laboratory",
    }]
}
CATEGORY_GE = {
    "coding": [{
        "system": "http://terminology.hl7.org/CodeSystem/v2-0074",
        "code": "GE",
        "display": "Genetics",
    }]
}
REFSEQ_COMPONENT = {
    "code": {
        "coding": [{
            "system": LOINC,
            "code": "48013-7",
            "display": "Genomic reference sequence ID",
        }]
    },
    "valueCodeableConcept": {
        "coding": [{
            "system": REFSEQ,
            "code": REFERENCE_SEQUENCE,
            "display": REFERENCE_SEQUENCE,
        }],
        "text": REFERENCE_SEQUENCE,
    },
}

TBFHIR_CODE_DISPLAY = {
    "coverage-breadth": "Fraction of bases at or above the minimum depth",
    "deeplex-codon-change": "Deeplex Myc-TB codon or nucleotide change",
    "deeplex-aa-change": "Deeplex Myc-TB amino acid change",
    "deeplex-amplicon-target": "Deeplex Myc-TB amplicon target",
    "deeplex-variant-category": "Deeplex Myc-TB variant reporting category",
    "deeplex-resistance-level": "Deeplex Myc-TB resistance level",
}


def div(text):
    return f'<div xmlns="http://www.w3.org/1999/xhtml">{xhtml_text(text)}</div>'


def with_meta(resource, meta):
    if not meta:
        return resource
    out = {}
    for key, value in resource.items():
        out[key] = value
        if key == "id":
            out["meta"] = meta
    return out


class SampleContext:
    def __init__(self, sample_id, fid, profile, performer, timestamp):
        self.sample_id = sample_id
        self.fid = fid
        self.profile = profile
        self.performer = performer
        self.timestamp = timestamp

    def subject_refs(self):
        refs = {
            "subject": {"reference": f"Patient/{self.fid}-patient"},
            "effectiveDateTime": self.timestamp,
        }
        if self.performer:
            refs["performer"] = [{"reference": self.performer["reference"]}]
        return refs


def tbfhir_code(code, text=None):
    display = TBFHIR_CODE_DISPLAY[code]
    return {
        "coding": [{"system": CS_OBSERVATION_CODE, "code": code, "display": display}],
        "text": text or display,
    }


def build_variant_observation(ctx, idx, variant, gene_map):
    gene = variant.get("gene", "unknown")
    target = variant.get("amplicon_target")
    codon_change = variant.get("codon_change", "")
    amino_acid = variant.get("amino_acid")
    allele_fraction = variant.get("allele_fraction")
    effect = variant.get("effect")
    category = variant.get("category")
    drug_pairs = variant.get("drug_pairs", [])

    components = [REFSEQ_COMPONENT]

    if gene and gene != "unknown":
        components.append({
            "code": {"coding": [{"system": LOINC, "code": "48018-6", "display": "Gene studied [ID]"}]},
            "valueCodeableConcept": gene_map.concept(gene),
        })

    if target:
        components.append({
            "code": tbfhir_code("deeplex-amplicon-target"),
            "valueString": str(target),
        })

    if codon_change:
        components.append(ctx.profile.codon_change_component(codon_change))

    if amino_acid and str(amino_acid).strip().lower() not in ("nan", "n/a", "uncharact.", "frameshift"):
        components.append(ctx.profile.amino_acid_component(amino_acid))

    if allele_fraction is not None:
        components.append({
            "code": {
                "coding": [{
                    "system": LOINC,
                    "code": "81258-6",
                    "display": "Sample variant allelic frequency [NFr]",
                }]
            },
            "valueQuantity": {
                "value": round(float(allele_fraction), 4),
                "system": "http://unitsofmeasure.org",
                "code": "1",
            },
        })

    if effect:
        so = get_effect_so_mapping(effect)
        val = (
            {"coding": [{"system": SEQUENCE_ONTOLOGY, "code": so["code"], "display": so["display"]}],
             "text": effect}
            if so else {"text": effect}
        )
        components.append({
            "code": {"coding": [{"system": LOINC, "code": "48019-4", "display": "DNA change type"}]},
            "valueCodeableConcept": val,
        })

    if category:
        components.append({
            "code": tbfhir_code("deeplex-variant-category"),
            "valueString": str(category),
        })

    level_notes = []
    for pair in drug_pairs:
        drug = pair.get("drug")
        who_grade = pair.get("who_grade")
        res_level = pair.get("resistance_level")

        if drug:
            snomed = get_drug_snomed_mapping(drug)
            drug_value = (
                {"coding": [{"system": SNOMED, "code": snomed["code"], "display": snomed["display"]}],
                 "text": drug}
                if snomed else {"text": drug}
            )
            components.append({
                "code": {
                    "coding": [{
                        "system": LOINC,
                        "code": "51963-7",
                        "display": "Medication assessed [Identifier]",
                    }]
                },
                "valueCodeableConcept": drug_value,
            })

        if who_grade:
            who_coding = ctx.profile.who_grade_coding(who_grade)
            sig_text = f"{who_grade} ({drug})" if drug else who_grade
            significance = {"coding": [who_coding], "text": sig_text} if who_coding else {"text": sig_text}
            components.append({
                "code": {
                    "coding": [{
                        "system": LOINC,
                        "code": "53037-8",
                        "display": "Genetic variation clinical significance [Imp]",
                    }]
                },
                "valueCodeableConcept": significance,
            })

        if res_level:
            level_notes.append(f"{res_level} ({drug})" if drug else str(res_level))

    if level_notes:
        components.append({
            "code": tbfhir_code("deeplex-resistance-level"),
            "valueString": "; ".join(dict.fromkeys(level_notes)),
        })

    text_parts = [f"Deeplex variant {gene} {codon_change}"]
    if amino_acid:
        text_parts.append(f"({amino_acid})")
    if allele_fraction is not None:
        text_parts.append(f"AF {allele_fraction * 100:.2f}%")
    if drug_pairs:
        summary_pairs = "; ".join(
            f"{p['drug']}: {p.get('who_grade') or p.get('resistance_level') or 'n/a'}"
            for p in drug_pairs
        )
        text_parts.append(f"- {summary_pairs}")

    observation = {
        "resourceType": "Observation",
        "id": f"{ctx.fid}-obs-{idx + 1}",
        "text": {"status": "generated", "div": div(" ".join(text_parts))},
        "status": "final",
        "category": [CATEGORY_LAB, CATEGORY_GE],
        "code": {"coding": [{"system": LOINC, "code": "69548-6", "display": "Genetic variant assessment"}]},
        "valueCodeableConcept": {
            "coding": [{"system": LOINC, "code": "LA9633-4", "display": "Present"}],
            "text": "Present",
        },
        **ctx.subject_refs(),
        "component": components,
    }
    return with_meta(observation, ctx.profile.meta("variant"))


def build_susceptibility_panel(ctx, resistant_drugs, coverage_info):
    coverage_assessed = bool(coverage_info and coverage_info.get("coverage_assessed"))
    coverage_drugs = {k.lower(): v for k, v in (coverage_info or {}).get("drugs", {}).items()}

    components = []
    counts = {"resistant": 0, "no_resistance_detected": 0, "indeterminate": 0}
    for drug_key, code, display in get_drug_panel_config():
        if drug_key in resistant_drugs:
            value_code, value_display, state = "LA6676-6", "Resistant", "resistant"
        else:
            drug_coverage = coverage_drugs.get(drug_key)
            if coverage_assessed and drug_coverage and drug_coverage.get("assessable"):
                value_code, value_display, state = "LA24225-7", "Susceptible", "no_resistance_detected"
            else:
                value_code, value_display, state = "LA9663-1", "Indeterminate", "indeterminate"
        counts[state] += 1

        component = {
            "code": {"coding": [{"system": LOINC, "code": code, "display": display}]},
            "valueCodeableConcept": {
                "coding": [{"system": LOINC, "code": value_code, "display": value_display}]
            },
        }
        if state == "indeterminate":
            drug_coverage = coverage_drugs.get(drug_key) or {}
            if not coverage_assessed:
                reason = (coverage_info or {}).get("reason", "no coverage data available for this sample")
            elif drug_coverage.get("inadequate_loci"):
                reason = "insufficient coverage at: " + ", ".join(drug_coverage["inadequate_loci"])
            elif drug_coverage.get("reason"):
                reason = drug_coverage["reason"]
            else:
                reason = "target coverage for this drug could not be confirmed"
            component["valueCodeableConcept"]["text"] = (
                f"Indeterminate - no resistance-associated mutation detected, but "
                f"susceptibility cannot be confirmed ({reason})"
            )
        components.append(component)

    summary = (
        f"{counts['resistant']} resistant, "
        f"{counts['no_resistance_detected']} no resistance detected, "
        f"{counts['indeterminate']} indeterminate"
    )
    observation = {
        "resourceType": "Observation",
        "id": f"{ctx.fid}-susceptibility-panel",
        "text": {
            "status": "generated",
            "div": div(
                f"Mycobacterial susceptibility panel for {ctx.fid}: {summary}. Indeterminate means no "
                f"resistance-associated mutation was detected but coverage or assay targeting of the "
                f"relevant loci could not be confirmed; it is not a susceptible result."
            ),
        },
        "status": "final",
        "category": [CATEGORY_LAB, CATEGORY_GE],
        "code": {
            "coding": [{
                "system": LOINC,
                "code": "89486-5",
                "display": "Mycobacterial susceptibility panel Qualitative by Genotype method",
            }]
        },
        **ctx.subject_refs(),
        "component": components,
    }
    return with_meta(observation, ctx.profile.meta("panel")), summary


def build_region_observations(ctx, coverage_info, gene_map):
    if not coverage_info or not coverage_info.get("coverage_assessed"):
        return []
    panel_drugs = {key for key, _c, _d in get_drug_panel_config()}
    targets = coverage_info.get("targets") or coverage_info.get("genes") or {}
    min_depth = coverage_info.get("min_depth", 10)
    observations = []

    for target in sorted(targets):
        info = targets[target]
        gene = info.get("gene") or target
        target_drugs = [d for d in info.get("drugs", []) if d.lower() in panel_drugs]
        if not target_drugs:
            continue
        breadth = info.get("breadth", info.get(f"breadth_at_{min_depth}x", 0.0))
        mean_depth = info.get("mean_depth", 0.0)
        status = "adequately covered" if info.get("adequate", False) else "NOT adequately covered"
        if info.get("low_coverage_flag"):
            status += " (Deeplex low-coverage flag)"

        region_components = [
            {"code": {"coding": [{"system": LOINC, "code": "48018-6", "display": "Gene studied [ID]"}]},
             "valueCodeableConcept": gene_map.concept(gene)},
            REFSEQ_COMPONENT,
            {"code": tbfhir_code("deeplex-amplicon-target"), "valueString": target},
            {"code": {"coding": [{"system": LOINC, "code": "82121-5", "display": "Allelic read depth"}]},
             "valueQuantity": {
                 "value": round(float(mean_depth), 2),
                 "unit": "reads per base pair",
                 "system": "http://unitsofmeasure.org",
                 "code": "[1]",
             }},
            {"code": tbfhir_code("coverage-breadth", f"Target coverage breadth (min depth {min_depth}x)"),
             "valueQuantity": {
                 "value": round(float(breadth) * 100.0, 2),
                 "unit": "%",
                 "system": "http://unitsofmeasure.org",
                 "code": "%",
             }},
        ]

        observation = {
            "resourceType": "Observation",
            "id": f"{ctx.fid}-region-{sanitize_id(target)}",
            "text": {
                "status": "generated",
                "div": div(
                    f"Region studied: {target} (gene {gene}; {', '.join(sorted(target_drugs))}) - "
                    f"{status}: {float(breadth) * 100:.1f}% breadth, mean depth {float(mean_depth):.1f}x"
                ),
            },
            "status": "final",
            "category": [CATEGORY_LAB, CATEGORY_GE],
            "code": {
                "coding": [{"system": LOINC, "code": "53041-0", "display": "DNA region of interest panel"}],
                "text": f"Region studied: {target}",
            },
            **ctx.subject_refs(),
            "component": region_components,
        }
        observations.append(with_meta(observation, ctx.profile.meta("region")))
    return observations


def build_lineage_observation(ctx, lineage_info):
    if not lineage_info:
        return None
    lineage = lineage_info.get("lineage", "unknown")
    if not lineage or lineage == "unknown":
        return None

    display = lineage_info.get("display") or lineage
    species = lineage_info.get("species")
    acceptability = lineage_info.get("acceptability")
    mixed = bool(lineage_info.get("mixed_infection"))
    populations = lineage_info.get("populations") or []
    spoligotype = lineage_info.get("spoligotype") or {}

    def attribute(code, attr_display):
        return {
            "coding": [{"system": CS_LINEAGE_ATTRIBUTE, "code": code, "display": attr_display}],
            "text": attr_display,
        }

    components = []
    if species:
        components.append({"code": attribute("lineage-species", "Species best match"), "valueString": str(species)})
    if acceptability:
        components.append({
            "code": attribute("sequencing-acceptability", "Sequencing result acceptability"),
            "valueString": str(acceptability),
        })
    if populations and populations[0].get("fraction") is not None:
        components.append({
            "code": attribute("lineage-fraction", "Primary lineage population fraction"),
            "valueQuantity": {
                "value": round(float(populations[0]["fraction"]), 4),
                "system": "http://unitsofmeasure.org",
                "code": "1",
            },
        })
    if mixed:
        components.append({"code": attribute("mixed-infection", "Potential mixed infection"), "valueBoolean": True})
    if len(populations) > 1:
        minor = populations[1]
        components.append({
            "code": attribute("minor-lineage", "Minor population lineage"),
            "valueString": minor.get("lineage") or minor.get("label") or "",
        })
        if minor.get("fraction") is not None:
            components.append({
                "code": attribute("minor-lineage-fraction", "Minor lineage population fraction"),
                "valueQuantity": {
                    "value": round(float(minor["fraction"]), 4),
                    "system": "http://unitsofmeasure.org",
                    "code": "1",
                },
            })
    if spoligotype.get("octal"):
        components.append({
            "code": attribute("spoligotype-octal", "Spoligotype octal code"),
            "valueString": str(spoligotype["octal"]),
        })
    if spoligotype.get("sit"):
        components.append({
            "code": attribute("spoligotype-sit", "Spoligotype international type (SIT)"),
            "valueString": str(spoligotype["sit"]),
        })

    text = f"Mycobacterial Lineage: {display}"
    if species:
        text += f" ({species})"
    if mixed and len(populations) > 1:
        pop_desc = ", ".join(
            f"{p['label']} ({p['percent']:.2f}%)" if p.get("percent") is not None else p["label"]
            for p in populations
        )
        text += f" [mixed infection: {pop_desc}]"

    codings = [{"system": CS_LINEAGE, "code": lineage, "display": f"M. tuberculosis {display}"}]
    if ctx.profile.lineage_legacy_coding:
        codings.append({"system": "http://tb-lineage.org", "code": lineage, "display": f"TB Lineage {display}"})

    value_text = display if display.lower().startswith("lineage") else f"Lineage {display}"
    observation = {
        "resourceType": "Observation",
        "id": f"{ctx.fid}-lineage",
        "text": {"status": "generated", "div": div(text)},
        "status": "final",
        "category": [CATEGORY_LAB, CATEGORY_GE],
        "code": {
            "coding": [{
                "system": LOINC,
                "code": "614-8",
                "display": "Mycobacterial strain [Type] in Isolate by Mycobacterial subtyping",
            }]
        },
        "valueCodeableConcept": {"coding": codings, "text": value_text},
        **ctx.subject_refs(),
    }
    if components:
        observation["component"] = components
    return with_meta(observation, ctx.profile.meta("lineage"))


def build_diagnostic_report(ctx, observations, variants_data):
    (
        resistance_class,
        resistance_description,
        resistant_genes,
        resistant_drugs,
        indeterminate_drugs,
    ) = classify_drug_resistance(observations)
    lineage_info = extract_lineage_info(observations)

    parts = [f"{resistance_class} ({resistance_description})"]
    if resistant_genes:
        parts.append(f"Detected resistance genes: {', '.join(resistant_genes)}")
    if resistant_drugs:
        parts.append(f"Detected drug resistance: {', '.join(resistant_drugs)}")
    if indeterminate_drugs:
        parts.append(
            "NOT ASSESSABLE (untargeted by Deeplex panel or coverage not confirmed; "
            f"susceptibility cannot be inferred): {', '.join(indeterminate_drugs)}"
        )
    if lineage_info:
        parts.append(f"TB {lineage_info} detected")
    parts.append("Assay: Deeplex Myc-TB")
    parts.append(f"Reference genome: {REFERENCE_SEQUENCE}")
    conclusion = ". ".join(parts)

    conclusion_codes = []
    if resistance_class:
        entry = {"text": resistance_class}
        coding = ctx.profile.conclusion_coding(resistance_class)
        if coding:
            entry["coding"] = [coding]
        conclusion_codes.append(entry)
    if lineage_info:
        conclusion_codes.append({"text": lineage_info})

    report_html = (
        '<div xmlns="http://www.w3.org/1999/xhtml">\n'
        "<h1>TB Genomic Analysis Report (Deeplex Myc-TB)</h1>\n"
        f"<p><strong>Sample ID:</strong> {xhtml_text(ctx.fid)}</p>\n"
        f"<p><strong>Report Date:</strong> {ctx.timestamp}</p>\n"
        f"<p><strong>Resistance Classification:</strong> {xhtml_text(resistance_class)}</p>\n"
        f"<p><strong>Conclusion:</strong> {xhtml_text(conclusion)}</p>\n"
    )
    variants = variants_data.get("variants") or []
    if variants:
        report_html += "<h2>Detected Variants</h2><ul>"
        for v in variants:
            aa = f" ({v['amino_acid']})" if v.get("amino_acid") else ""
            af = f" [{v['allele_fraction'] * 100:.2f}%]" if v.get("allele_fraction") is not None else ""
            cat = v.get("category", "")
            report_html += (
                f"<li>{xhtml_text(v['gene'])}: {xhtml_text(v['codon_change'])}"
                f"{xhtml_text(aa)}{xhtml_text(af)} ({xhtml_text(cat)})</li>"
            )
        report_html += "</ul>"
    if lineage_info:
        report_html += f"<p><strong>Mycobacterial Lineage:</strong> {xhtml_text(lineage_info)}</p>"
    report_html += "</div>"

    report = {
        "resourceType": "DiagnosticReport",
        "id": f"{ctx.fid}-genomic-report",
        "text": {
            "status": "generated",
            "div": div(f"TB Deeplex Myc-TB genomic analysis report for sample {ctx.fid}. {conclusion}"),
        },
        "status": "final",
        "category": [CATEGORY_GE],
        "code": ctx.profile.report_code(),
        "subject": {"reference": f"Patient/{ctx.fid}-patient"},
        "effectiveDateTime": ctx.timestamp,
        "issued": ctx.timestamp,
        "result": [{"reference": f"Observation/{obs['id']}"} for obs in observations if obs.get("id")],
        "conclusion": conclusion,
        "conclusionCode": conclusion_codes,
        "presentedForm": [{
            "contentType": "text/html",
            "language": "en-US",
            "title": "TB Genomic Analysis Report (Deeplex Myc-TB)",
            "data": base64.b64encode(report_html.encode("utf-8")).decode("ascii"),
        }],
    }
    org_id = ctx.performer["reference"].split("/", 1)[1] if ctx.performer else None
    identifier = ctx.profile.identifier("diagnostic-report", f"TB-DEEPLEX-{ctx.fid}-{today_compact()}", org_id)
    if identifier:
        report["identifier"] = [identifier]
    if ctx.performer:
        report["performer"] = [dict(ctx.performer)]
    return with_meta(report, ctx.profile.meta("report")), resistance_class


def build_device(profile, pipeline_info):
    version = pipeline_info.get("pipeline_version", "unknown")
    device_id = f"tb-deeplex-analysis-{sanitize_id(version) if version else 'unknown'}"
    properties = []

    def prop_type(code, display):
        return {
            "coding": [{"system": CS_PIPELINE_PROPERTY, "code": code, "display": display}],
            "text": display,
        }

    for key, code, display in (
        ("source_repository", "source-repository", "Source repository"),
        ("assay_platform", "assay-platform", "Targeted sequencing assay platform"),
        ("resistance_calling", "resistance-calling-mode", "Resistance calling mode"),
    ):
        if pipeline_info.get(key):
            properties.append({
                "type": prop_type(code, display),
                "valueCode": [{"text": str(pipeline_info[key])}],
            })

    for key, code, display in (
        ("coverage_min_depth", "coverage-min-depth", "Coverage assessability depth threshold"),
        ("coverage_min_breadth", "coverage-min-breadth", "Coverage assessability breadth threshold"),
    ):
        value = pipeline_info.get(key)
        if value is None:
            continue
        properties.append({
            "type": prop_type(code, display),
            "valueQuantity": [{
                "value": float(value),
                "system": "http://unitsofmeasure.org",
                "code": "1",
            }],
        })

    device = {
        "resourceType": "Device",
        "id": device_id,
        "status": "active",
        "deviceName": [{"name": "TBtoFHIR-Deeplex", "type": "manufacturer-name"}],
        "type": {
            "coding": [{
                "system": SNOMED,
                "code": "706689003",
                "display": "Application program software",
            }],
            "text": "Bioinformatics analysis pipeline",
        },
        "version": [{"type": {"text": "software-version"}, "value": str(version)}],
    }
    if properties:
        device["property"] = properties
    return with_meta(device, profile.meta("device"))


def build_provenance(ctx, targets, device_id, source_description):
    agents = [{
        "type": {
            "coding": [{
                "system": "http://terminology.hl7.org/CodeSystem/provenance-participant-type",
                "code": "assembler",
                "display": "Assembler",
            }]
        },
        "who": {"reference": f"Device/{device_id}", "display": "TBtoFHIR-Deeplex"},
    }]
    if ctx.performer:
        agents.append({
            "type": {
                "coding": [{
                    "system": "http://terminology.hl7.org/CodeSystem/provenance-participant-type",
                    "code": "performer",
                    "display": "Performer",
                }]
            },
            "who": dict(ctx.performer),
        })
    provenance = {
        "resourceType": "Provenance",
        "id": f"{ctx.fid}-provenance",
        "target": targets,
        "recorded": ctx.timestamp,
        "activity": {
            "coding": [{
                "system": "http://terminology.hl7.org/CodeSystem/v3-DataOperation",
                "code": "CREATE",
                "display": "create",
            }]
        },
        "agent": agents,
    }
    if source_description:
        provenance["entity"] = [{"role": "derivation", "what": {"display": source_description}}]
    return with_meta(provenance, ctx.profile.meta("provenance"))


def load_json(path):
    if not path:
        return None
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--variants_json", required=True, help="this sample's <id>.variants.json")
    p.add_argument("--sample_id", required=True, help="sample identifier (exact)")
    p.add_argument("--output", required=True, help="output Bundle JSON")
    p.add_argument("--lineage_json", help="this sample's <id>.lineage.json")
    p.add_argument("--coverage_json", help="this sample's <id>.coverage.json")
    p.add_argument("--gene_map", help="optional TSV gene<TAB>ncbi_gene_id extending the built-in map")
    p.add_argument("--fhir_profile", default="generic", choices=["generic", "satusehat"])
    p.add_argument("--identifier_system_base", default=None,
                   help="base URI for business identifiers in the generic profile")
    p.add_argument("--performer_org_id", default=None,
                   help="FHIR id of the performing laboratory Organization (not PHI)")
    p.add_argument("--performer_org_name", default=None)
    p.add_argument("--pipeline_version", default="unknown")
    p.add_argument("--source_repository", default=SOURCE_REPOSITORY)
    p.add_argument("--coverage_min_depth", type=float, default=None)
    p.add_argument("--coverage_min_breadth", type=float, default=None)
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if not os.path.exists(args.variants_json) or os.path.getsize(args.variants_json) == 0:
        sys.exit(f"ERROR: variants JSON missing or empty: {args.variants_json}")

    profile = get_profile(args.fhir_profile, args.identifier_system_base)
    fid = fhir_id(args.sample_id)
    performer = None
    if args.performer_org_id:
        performer = {"reference": f"Organization/{args.performer_org_id}"}
        if args.performer_org_name:
            performer["display"] = args.performer_org_name
    ctx = SampleContext(args.sample_id, fid, profile, performer, now_iso())
    gene_map = GeneMap(args.gene_map)

    variants_data = load_json(args.variants_json)
    lineage_info = load_json(args.lineage_json)
    coverage_info = load_json(args.coverage_json)

    for label, info in (("variants", variants_data), ("lineage", lineage_info), ("coverage", coverage_info)):
        if info and info.get("sample_id") and fhir_id(info["sample_id"]) != fid:
            sys.exit(f"ERROR: {label} file is for sample {info['sample_id']!r}, not {args.sample_id!r}")

    variant_observations = []
    skipped = []
    for idx, var in enumerate(variants_data.get("variants", [])):
        try:
            variant_observations.append(build_variant_observation(ctx, idx, var, gene_map))
        except (ValueError, KeyError, TypeError) as exc:
            skipped.append((idx, f"{var.get('gene')}:{var.get('codon_change')}", str(exc)))

    resistant_drugs = {d.lower().strip() for d in variants_data.get("resistant_drugs", [])}
    panel, panel_summary = build_susceptibility_panel(ctx, resistant_drugs, coverage_info)
    observations = variant_observations + [panel] + build_region_observations(ctx, coverage_info, gene_map)
    lineage_obs = build_lineage_observation(ctx, lineage_info)
    if lineage_obs:
        observations.append(lineage_obs)

    report, resistance_class = build_diagnostic_report(ctx, observations, variants_data)
    device = build_device(profile, {
        "pipeline_version": args.pipeline_version,
        "source_repository": args.source_repository,
        "assay_platform": variants_data.get("assay", "Deeplex Myc-TB"),
        "resistance_calling": variants_data.get("resistance_calling", "who_and_deeplex"),
        "coverage_min_depth": args.coverage_min_depth,
        "coverage_min_breadth": args.coverage_min_breadth,
    })
    targets = [{"reference": f"DiagnosticReport/{report['id']}"}] + [
        {"reference": f"Observation/{obs['id']}"} for obs in observations
    ]
    source_name = variants_data.get("source_file") or os.path.basename(args.variants_json)
    provenance = build_provenance(
        ctx, targets, device["id"], f"Deeplex Myc-TB workbook results for {fid} ({source_name})"
    )

    resources = point_references_at_entries([report] + observations + [device, provenance])
    bundle = {
        "resourceType": "Bundle",
        "id": bundle_id("genomic", fid),
        "type": "collection",
        "timestamp": ctx.timestamp,
        "entry": [{"fullUrl": full_url(r["resourceType"], r["id"]), "resource": r} for r in resources],
    }
    with open(args.output, "w", encoding="utf-8") as out:
        json.dump(bundle, out, indent=2, ensure_ascii=False)

    print(f"\nSummary for {args.sample_id} (FHIR id {fid}, profile {profile.name}):")
    print(f"  variants written        : {len(variant_observations)}")
    print(f"  records skipped (error) : {len(skipped)}")
    for idx, location, message in skipped[:10]:
        print(f"      - record {idx} at {location}: {message}")
    print(f"  resistant drugs detected: {', '.join(sorted(resistant_drugs)) or 'none'}")
    print(f"  susceptibility panel    : {panel_summary}")
    print(f"  classification          : {resistance_class}")
    if gene_map.unmapped:
        print(
            f"  genes without an NCBI GeneID: {len(gene_map.unmapped)} (text only): "
            f"{', '.join(sorted(gene_map.unmapped))}"
        )
    if skipped:
        sys.exit(f"ERROR: {len(skipped)} variant record(s) could not be converted")


if __name__ == "__main__":
    main()
