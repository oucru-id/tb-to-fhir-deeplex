include { samplesheetToList } from 'plugin/nf-schema'
include { DEEPLEX_EXTRACT   } from '../modules/local/deeplex_extract'
include { SAMPLE_REPORT     } from '../modules/local/sample_report'
include { FHIR              } from '../subworkflows/local/fhir'

def workbooksFromSheet(String sheet) {
    def workbooks = []
    def rows = samplesheetToList(sheet, "${projectDir}/assets/schema_input.json")
    rows.each { row ->
        def meta = row[0]
        def xlsx = row[1]
        workbooks << [meta: [id: meta.id], file: xlsx]
    }
    return workbooks
}

def workbooksFromDirectory() {
    def workbooks = []
    if (params.deeplex_dir) {
        files("${params.deeplex_dir}/*.xlsx")
            .findAll { f -> !f.name.startsWith('~$') }
            .sort { f -> f.name }
            .each { f ->
                def id = f.name.replaceFirst(/\.xlsx$/, '').replaceAll(/[^A-Za-z0-9._-]/, '_')
                workbooks << [meta: [id: id], file: f]
            }
    }
    return workbooks
}

def validateWorkbooks(workbooks) {
    if (!workbooks) {
        error "No Deeplex workbooks found. Give --input samplesheet.csv (columns batch,deeplex_xlsx) " +
              "or --deeplex_dir <dir-with-xlsx>."
    }
    def seen = [:]
    workbooks.each { wb ->
        def id = wb.meta.id
        if (seen.containsKey(id)) {
            error "Batch id '${id}' appears more than once"
        }
        seen[id] = true
    }
    if (params.fhir_server_url && !params.patient_mapping && !params.external_refs) {
        error "--fhir_server_url uploads linked transaction bundles, which need --patient_mapping or --external_refs"
    }
}

workflow TBFHIR_DEEPLEX {
    main:
    def workbooks = params.input ? workbooksFromSheet(params.input) : workbooksFromDirectory()
    validateWorkbooks(workbooks)
    log.info "Deeplex workbooks: ${workbooks.size()}"

    def no_file  = file("${projectDir}/assets/NO_FILE", checkIfExists: true)
    def gene_map = params.gene_map ? file(params.gene_map, checkIfExists: true) : no_file

    ch_workbooks = channel.fromList(workbooks).map { wb -> [wb.meta, wb.file] }
    ch_versions  = channel.empty()

    DEEPLEX_EXTRACT(ch_workbooks)
    ch_versions = ch_versions.mix(DEEPLEX_EXTRACT.out.versions.first())

    DEEPLEX_EXTRACT.out.summary
        .collectFile(name: 'extraction_summary.tsv', keepHeader: true,
                     sort: { f -> f.text }, storeDir: "${params.outdir}/qc")

    ch_variants = DEEPLEX_EXTRACT.out.variants
        .flatten()
        .map { f -> [[id: f.name.replaceFirst(/\.variants\.json$/, '')], f] }
    ch_lineage = DEEPLEX_EXTRACT.out.lineage
        .flatten()
        .map { f -> [[id: f.name.replaceFirst(/\.lineage\.json$/, '')], f] }
    ch_coverage = DEEPLEX_EXTRACT.out.coverage
        .flatten()
        .map { f -> [[id: f.name.replaceFirst(/\.coverage\.json$/, '')], f] }

    ch_sample_inputs = ch_variants
        .map { meta, f -> [meta.id, meta, f] }
        .join(ch_lineage.map { meta, f -> [meta.id, f] }, failOnMismatch: true, failOnDuplicate: true)
        .join(ch_coverage.map { meta, f -> [meta.id, f] }, failOnMismatch: true, failOnDuplicate: true)
        .map { _id, meta, vjson, ljson, cjson -> [meta, vjson, ljson, cjson] }

    SAMPLE_REPORT(ch_sample_inputs)
    ch_versions = ch_versions.mix(SAMPLE_REPORT.out.versions.first())

    FHIR(ch_variants, ch_lineage, ch_coverage, gene_map, no_file)
    ch_versions = ch_versions.mix(FHIR.out.versions)

    def versions_header = (
        "\"Workflow\":\n    TBtoFHIR-Deeplex: ${workflow.manifest.version}\n" +
        "    Nextflow: ${nextflow.version}\n" +
        "    fhir_profile: ${params.fhir_profile}\n" +
        "    resistance_calling: ${params.resistance_calling}\n"
    ).toString()
    ch_versions
        .unique()
        .collectFile(name: 'versions_collected.yml', sort: true, newLine: true)
        .map { collected -> versions_header + collected.text }
        .collectFile(name: 'software_versions.yml', storeDir: "${params.outdir}/pipeline_info")

    emit:
    genomic = FHIR.out.genomic
    bundles = FHIR.out.bundles
}
