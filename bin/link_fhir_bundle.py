#!/usr/bin/env python3
"""Link PHI-free Deeplex genomic Bundles with external Patient UUID mappings into FHIR
transaction Bundles (PUT or POST) ready for validation and server upload.
"""

import argparse
import copy
import csv
import json
import os
import sys

from tbfhir_common import bundle_id, fhir_id, full_url, now_iso, walk_references
from tbfhir_profiles import get_profile

EXTERNAL_TYPES = {"Organization", "Location"}
ORDER = ["Device", "DiagnosticReport", "Observation", "Provenance"]


class LinkError(Exception):
    pass


def load_bundle(path):
    with open(path, encoding="utf-8") as handle:
        bundle = json.load(handle)
    if bundle.get("resourceType") != "Bundle":
        raise LinkError(f"{path}: not a FHIR Bundle")
    return [e["resource"] for e in bundle.get("entry", [])]


def load_patient_mapping_csv(path):
    """Load sample_id,patient_uuid CSV into {fhir_id: {'Patient': uuid}}."""
    if not path or not os.path.exists(path):
        raise LinkError(f"patient mapping file not found: {path}")
    with open(path, newline="", encoding="utf-8-sig") as handle:
        lines = list(handle)
    while lines and (lines[0].lstrip().startswith("#") or not lines[0].strip()):
        lines.pop(0)
    if not lines:
        return {}
    reader = csv.DictReader(lines)
    headers = [str(h or "").strip().lower().replace(" ", "_") for h in (reader.fieldnames or [])]
    sample_key = next((k for k in ("sample_id", "sampleid") if k in headers), None)
    if sample_key is None or "patient_uuid" not in headers:
        raise LinkError(
            f"{path}: expected columns 'sample_id' and 'patient_uuid' (found: {', '.join(headers)})"
        )
    refs = {}
    seen_fid = {}
    for lineno, raw in enumerate(reader, 2):
        row = {
            str(k or "").strip().lower().replace(" ", "_"): str(v or "").strip()
            for k, v in raw.items() if k is not None
        }
        if not any(row.values()):
            continue
        sample_id = row.get(sample_key, "")
        uuid_val = row.get("patient_uuid", "")
        if not sample_id:
            raise LinkError(f"{path}: row {lineno - 1} has no sample_id")
        if not uuid_val:
            continue
        fid = fhir_id(sample_id)
        if fid in seen_fid:
            raise LinkError(
                f"{path}: sample ids {seen_fid[fid]!r} and {sample_id!r} collide as FHIR id {fid!r}"
            )
        seen_fid[fid] = sample_id
        refs[fid] = {"Patient": uuid_val}
    return refs


def by_type(resources, rtype):
    return [r for r in resources if r["resourceType"] == rtype]


def ref(resource):
    return f"{resource['resourceType']}/{resource['id']}"


def link_sample(genomic, external, profile, request_method, timestamp):
    resources = copy.deepcopy(genomic)
    reports = by_type(resources, "DiagnosticReport")
    if len(reports) != 1:
        raise LinkError(f"genomic bundle has {len(reports)} DiagnosticReports, expected 1")
    report = reports[0]
    fid = report["id"][: -len("-genomic-report")]
    sample_external = external.get(fid, {})

    resources.sort(key=lambda r: ORDER.index(r["resourceType"]) if r["resourceType"] in ORDER else len(ORDER))

    index = {ref(r): full_url(r["resourceType"], r["id"]) for r in resources}
    full_urls = set(index.values())
    unresolved = []

    def resolve(value):
        if value in index:
            return index[value]
        if value in full_urls:
            return value
        rtype, _, rid = value.partition("/")
        if rtype in sample_external and rid.startswith(fid):
            return f"{rtype}/{sample_external[rtype]}"
        if rtype in EXTERNAL_TYPES or value.startswith(("http://", "https://", "#")):
            return value
        unresolved.append(value)
        return value

    for resource in resources:
        walk_references(resource, resolve)
    if unresolved:
        raise LinkError(f"sample {fid}: unresolved reference(s): {', '.join(sorted(set(unresolved)))}")

    entries = []
    for resource in resources:
        entry = {"fullUrl": index[ref(resource)], "resource": resource}
        if request_method == "POST":
            request = {"method": "POST", "url": resource["resourceType"]}
            resource.pop("id", None)
        else:
            request = {"method": "PUT", "url": ref(resource)}
        entry["request"] = request
        entries.append(entry)

    return fid, {
        "resourceType": "Bundle",
        "id": bundle_id("transaction", fid),
        "meta": profile.bundle_meta(timestamp),
        "type": "transaction",
        "timestamp": timestamp,
        "entry": entries,
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--genomic", nargs="+", required=True, help="genomic bundle JSON file(s)")
    p.add_argument("--patient_mapping", help="CSV with columns sample_id,patient_uuid")
    p.add_argument("--external_refs", help='JSON {fhir_id: {"Patient": "<server uuid>", ...}}')
    p.add_argument("--fhir_profile", default="generic", choices=["generic", "satusehat"])
    p.add_argument("--identifier_system_base", default=None)
    p.add_argument("--bundle_request_method", default="PUT", choices=["PUT", "POST"])
    p.add_argument("--require_mapping", action="store_true",
                   help="fail when a sample has no Patient mapping")
    p.add_argument("--outdir", default=".")
    args = p.parse_args(argv)

    profile = get_profile(args.fhir_profile, args.identifier_system_base)
    external = {}

    if args.patient_mapping and os.path.exists(args.patient_mapping):
        try:
            for fid, refs in load_patient_mapping_csv(args.patient_mapping).items():
                external.setdefault(fid, {}).update(refs)
        except LinkError as exc:
            sys.exit(f"ERROR: {exc}")

    if args.external_refs and os.path.exists(args.external_refs):
        with open(args.external_refs, encoding="utf-8") as handle:
            for fid, refs in json.load(handle).items():
                external.setdefault(fhir_id(fid), {}).update(refs)

    os.makedirs(args.outdir, exist_ok=True)
    timestamp = now_iso()
    summary = []
    errors = []

    for path in sorted(args.genomic):
        genomic = load_bundle(path)
        report = next(iter(by_type(genomic, "DiagnosticReport")), None)
        if report is None:
            errors.append(f"{path}: no DiagnosticReport")
            continue
        fid = report["id"][: -len("-genomic-report")]
        if "Patient" not in external.get(fid, {}):
            summary.append((fid, "missing_mapping", ""))
            continue
        try:
            fid, bundle = link_sample(genomic, external, profile, args.bundle_request_method, timestamp)
        except LinkError as exc:
            errors.append(str(exc))
            summary.append((fid, "error", ""))
            continue
        out = os.path.join(args.outdir, f"{fid}.bundle.fhir.json")
        with open(out, "w", encoding="utf-8") as handle:
            json.dump(bundle, handle, indent=2, ensure_ascii=False)
        summary.append((fid, "linked", os.path.basename(out)))

    with open(os.path.join(args.outdir, "link_summary.tsv"), "w", encoding="utf-8") as handle:
        handle.write("fhir_id\tstatus\tbundle\n")
        for row in summary:
            handle.write("\t".join(row) + "\n")

    missing = [r[0] for r in summary if r[1] == "missing_mapping"]
    linked = sum(1 for r in summary if r[1] == "linked")
    print(f"linked {linked} sample(s); {len(missing)} without patient mapping")
    if missing:
        print(f"WARNING: no patient mapping, genomic bundle only: {', '.join(missing)}")
    if errors:
        sys.exit("ERROR:\n  " + "\n  ".join(errors))
    if missing and args.require_mapping:
        sys.exit(f"ERROR: --require_mapping: no patient mapping for {', '.join(missing)}")


if __name__ == "__main__":
    main()
