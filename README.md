# TB Deeplex Myc-TB to FHIR Genomics Pipeline (`tb-to-fhir-deeplex`)

A Nextflow pipeline for converting *Mycobacterium tuberculosis* **Deeplex® Myc-TB** Excel genomic
results into HL7 FHIR R4 `DiagnosticReport` and genomics `Observation` resources conforming to the
[HL7 Genomics Reporting IG 3.0.0](https://hl7.org/fhir/uv/genomics-reporting/STU3/), aligned with
[oucru-id/tb-to-fhir-full](https://github.com/oucru-id/tb-to-fhir-full).

## Key features

- **Zero external Python dependencies**: reads Deeplex `.xlsx` workbooks (`Drug resistance variants`,
  `Uncharacterised variants`, `Phylo_Syn variants`, and `Metrics`) using Python 3 standard library
  only, running cleanly in pinned BioContainers (`quay.io/biocontainers/python:3.12.12`) or bare
  Python ≥ 3.10.
- **Accurate Deeplex extraction**: dynamically locates `Sample ID` across all sheets, preserves
  exact laboratory accessions, extracts allele frequencies (`%`) as LOINC `81258-6`, canonicalizes
  Deeplex amplicon targets (`rpoB1`/`rpoB2` → `rpoB`, `rrs1`/`rrs2` → `rrs`, `gidB` → `gid`,
  `rv0678` → `Rv0678`) with verified NCBI GeneIDs, aligns multi-drug pipe-delimited entries (e.g.
  `INH-ETH / fabG1`), deduplicates variants across sheets, and filters non-variant placeholders
  (`wt*`, `uncharact.`).
- **Configurable resistance calling**:
  - `--resistance_calling who_and_deeplex` (default): calls resistance for WHO Groups 1–2 (`Assoc w R`
    / `Assoc w R - Interim`) **or** Tab 1 Deeplex resistance levels (`Resistant`, `High`, `Moderate`,
    `Low`) matching Deeplex's Resistotype (e.g., `ahpC` promoter variants).
  - `--resistance_calling who_only`: strict WHO Catalogue Groups 1–2 only.
- **Coverage-gated 3-state susceptibility panel**: uses the Deeplex `Metrics` sheet (`Mean Depth`,
  `Coverage Breadth`), per-target `low coverage` flags, and `Sequencing result acceptability`
  (`+++`/`++`/`+`/`-`/`ND`/`NTM`) to report `Resistant` (`LA6676-6`), `Susceptible` (`LA24225-7`),
  or `Indeterminate` (`LA9663-1`). Untargeted drugs (`delamanid`, `pretomanid`, `cycloserine`) and
  inadequately covered targets are always reported **Indeterminate**, never falsely susceptible.
- **Structured lineage & mixed-infection reporting**: parses primary/minor populations, population
  fractions, mixed-infection flags, spoligotype (octal / SIT), and sequencing acceptability into
  FHIR-valid codes and components.
- **Two FHIR profiles**:
  - `generic` (default): plain HL7 Genomics Reporting IG 3.0.0 (`genomic-report`, LOINC `51969-4`).
  - `satusehat`: adds Indonesian Ministry of Health SATUSEHAT / Kemkes profiles, `genomics` tag,
    and Kemkes codings (`SP000478`–`SP000481`, `SP000800`, `48005-3`, `TB-SO`, `OV000435`).
- **Built-in HL7 FHIR validation & secret-gated upload**: validates every Bundle with pinned HAPI
  `validator_cli.jar` (`6.5.26`) against `hl7.fhir.uv.genomics-reporting#3.0.0` + local CodeSystems,
  and uploads only validated linked transaction Bundles via Nextflow secrets.

## Requirements

You need [Nextflow](https://www.nextflow.io/) ≥ 25.04 and **one** of the following:

| Profile | Provides the tools via |
|---|---|
| `-profile docker` (or `podman`) | pinned containers (`quay.io/biocontainers/python:3.12.12`, `eclipse-temurin:21-jre`) |
| `-profile singularity` (or `apptainer`) | the same images on HPC |
| `-profile conda` (or `mamba`) | pinned `conda-forge` Python 3.12 + OpenJDK 21 |
| none | `python3` (≥ 3.10, stdlib only) and `java` (≥ 17) on `PATH` |

## Quick start

```bash
git clone https://github.com/oucru-id/tb-to-fhir-deeplex.git
cd tb-to-fhir-deeplex

# verify wiring (no containers or tools needed)
nextflow run . -profile test_stub -stub-run

# end-to-end synthetic Deeplex test with HAPI FHIR Validator (0 errors)
nextflow run . -profile test,docker
```

## Input

### Samplesheet (recommended)

```csv
batch,deeplex_xlsx
run01,/data/deeplex_run_01.xlsx
run02,/data/deeplex_run_02.xlsx
```

```bash
nextflow run oucru-id/tb-to-fhir-deeplex --input samplesheet.csv --outdir results -profile docker
```

### Directory mode

```bash
nextflow run . --deeplex_dir /data/Deeplex --outdir results -profile docker
```

Sample IDs inside workbooks must match `^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$` (use laboratory
accessions, never 16-digit NIKs).

## FHIR output

This pipeline outputs **Deeplex FHIR + `DiagnosticReport` resources only** (no clinical Patient /
Specimen / Encounter creation):

| Layer | Output | Contains |
|---|---|---|
| Genomic (always) | `fhir/genomic/<id>.genomic.fhir.json` | PHI-free `collection` Bundle: `DiagnosticReport`, variant / susceptibility-panel / region-studied / lineage `Observation`s, `Device`, `Provenance` (`subject: Patient/<id>-patient`). |
| Linked transaction (optional, with `--patient_mapping` or `--external_refs`) | `fhir/bundle/<id>.bundle.fhir.json` | FHIR `transaction` Bundle (`PUT` or `POST`) rewriting `subject` to an existing server `Patient/<uuid>` and resolving all internal references to `urn:uuid:...`. |

### Linking to pre-existing server Patient UUIDs

Provide a CSV (`sample_id,patient_uuid`; template in `assets/patient_mapping_template.csv`) or JSON
(`{fhir_id: {"Patient": "<server uuid>"}}`):

```bash
nextflow run . \
  --deeplex_dir /data/Deeplex \
  --patient_mapping /site/sampletopatientid_mapping.csv \
  --fhir_profile satusehat \
  --outdir results
```

### Upload

Upload runs only when `--fhir_server_url` is set, and only for linked transaction bundles that
passed validation. Credentials are stored as Nextflow secrets, never CLI parameters:

```bash
nextflow secrets set TBFHIR_CLIENT_ID     '<client id>'
nextflow secrets set TBFHIR_CLIENT_SECRET '<client secret>'

nextflow run . \
  --input samplesheet.csv \
  --patient_mapping /site/sampletopatientid_mapping.csv \
  --fhir_profile satusehat \
  --fhir_server_url https://<server>/fhir \
  --fhir_auth_url https://<sso>/realms/<realm>
```

Standalone SATUSEHAT token and Patient UUID lookup helpers are in `tools/satusehat/` and store
tokens in `$TBFHIR_HOME` (default `~/.tbfhir`, mode `0600`), never inside the repository.

## Output structure

```text
results/
├── pipeline_info/          execution report, timeline, trace, DAG, software_versions.yml
├── qc/
│   ├── extraction_summary.tsv
│   └── coverage/           <id>.coverage.json
├── variants/               <id>.variants.json
├── lineage/                <id>.lineage.json
├── reports/                <id>.summary_report.txt
└── fhir/
    ├── genomic/            <id>.genomic.fhir.json           (PHI-free)
    ├── bundle/             <id>.bundle.fhir.json, link_summary.tsv
    ├── validation/         validation_summary.tsv, validation_<n>.json
    └── upload/             <id>.bundle.upload.json
```

## Support

[GitHub Issues](https://github.com/oucru-id/tb-to-fhir-deeplex/issues)
