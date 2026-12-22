# Changelog

## [2.0.0]
- Added automated HAPI FHIR validation (`FHIR_VALIDATE` + `FHIR_VALIDATION_SUMMARY`) against
  `hl7.fhir.uv.genomics-reporting#3.0.0` and local `assets/fhir/` CodeSystems.
- Gated FHIR upload to validated linked transaction bundles only, running serially (`maxForks 1`)
  with Nextflow secrets (`TBFHIR_CLIENT_ID`, `TBFHIR_CLIENT_SECRET`, `TBFHIR_API_KEY`).
- Fixed `Sample ID` column lookup across sheets.
- Added 3-state coverage-gated susceptibility (`Resistant`, `Susceptible`, `Indeterminate`) driven
  by the Deeplex `Metrics` sheet, `low coverage` flags, and `Sequencing result acceptability`.
  Untargeted drugs (`delamanid`, `pretomanid`, `cycloserine`) are always reported `Indeterminate`.
- Added `--resistance_calling who_and_deeplex` (default) and `who_only` modes so Tab 1 non-WHO
  Deeplex calls (e.g. `ahpC` promoter variants) are accurately handled.
- Filtered `"uncharact."` placeholders, deduplicated cross-sheet variants, aligned multi-drug
  pipe-delimited entries (e.g. `INH-ETH / fabG1`), and extracted allele frequencies (`81258-6`).
- Corrected NCBI GeneIDs, canonicalized Deeplex amplicon target names, and emitted text-only for unmapped
  genes.
- Added `region-studied` (`53041-0`), structured mixed-infection/spoligotype `lineage` (`614-8`),
  `Device`, `Provenance`, deterministic `uuid5` `fullUrl`s, dual profiles, and human-readable `.summary_report.txt` reports.

## [1.4.1]
- Initial Deeplex Excel-to-FHIR pipeline.
