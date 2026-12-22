# Changelog

## [2.0.0]

### Architecture & Workflow
- Reorganised pipeline to match `oucru-id/tb-to-fhir-full` (`v2.0.2`): `manifest`, `nf-schema@2.5.1`
  + `nextflow_schema.json`, `assets/schema_input.json`, modular `conf/`, `workflows/`,
  `subworkflows/local/`, `modules/local/` with `stub:` blocks, executable `bin/` scripts on `PATH`,
  and pinned BioContainers / Conda profiles (`docker`, `podman`, `singularity`, `apptainer`,
  `conda`, `mamba`).
- Eliminated `pandas`, `numpy`, `openpyxl`, and `requests` runtime dependencies via a pure-stdlib
  OpenXML reader (`bin/xlsx_reader.py`) and stdlib HTTP uploader (`bin/upload_fhir.py`).
- Renamed `--results_dir` to `--outdir` and `--mapping_file` to `--patient_mapping`.
- Added automated HAPI FHIR validation (`FHIR_VALIDATE` + `FHIR_VALIDATION_SUMMARY`) against
  `hl7.fhir.uv.genomics-reporting#3.0.0` and local `assets/fhir/` CodeSystems.
- Gated FHIR upload to validated linked transaction bundles only, running serially (`maxForks 1`)
  with Nextflow secrets (`TBFHIR_CLIENT_ID`, `TBFHIR_CLIENT_SECRET`, `TBFHIR_API_KEY`).
- Moved standalone SATUSEHAT helpers to `tools/satusehat/` using `$TBFHIR_HOME` (`0600`) and added
  `tools/dev/check_no_phi.py`, `.gitleaks.toml`, `.pre-commit-config.yaml`, `pytest` suite, and
  GitHub Actions CI.

### Deeplex Processing & Clinical Safety Fixes
- Fixed `Sample ID` column lookup across sheets (Tab 1 leading row index column no longer breaks
  real laboratory sample IDs).
- Added 3-state coverage-gated susceptibility (`Resistant`, `Susceptible`, `Indeterminate`) driven
  by the Deeplex `Metrics` sheet, `low coverage` flags, and `Sequencing result acceptability`.
  Untargeted drugs (`delamanid`, `pretomanid`, `cycloserine`) are always reported `Indeterminate`.
- Added `--resistance_calling who_and_deeplex` (default) and `who_only` modes so Tab 1 non-WHO
  Deeplex calls (e.g. `ahpC` promoter variants) are accurately handled.
- Filtered `"uncharact."` placeholders, deduplicated cross-sheet variants, aligned multi-drug
  pipe-delimited entries (e.g. `INH-ETH / fabG1`), and extracted allele frequencies (`81258-6`).
- Corrected NCBI GeneIDs, canonicalized Deeplex amplicon target names (`rpoB1`/`rpoB2` → `rpoB`,
  `rrs1`/`rrs2` → `rrs`, `gidB` → `gid`, `rv0678` → `Rv0678`), and emitted text-only for unmapped
  genes.
- Added `region-studied` (`53041-0`), structured mixed-infection/spoligotype `lineage` (`614-8`),
  `Device`, `Provenance`, deterministic `uuid5` `fullUrl`s, dual profiles (`generic` default /
  `satusehat` opt-in), and human-readable `.summary_report.txt` reports.

## [1.4.1]

- Initial Deeplex Excel-to-FHIR pipeline.
