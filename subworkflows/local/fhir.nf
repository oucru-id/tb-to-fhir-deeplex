include { FHIR_GENOMIC                           } from '../../modules/local/fhir_genomic'
include { FHIR_LINK                              } from '../../modules/local/fhir_link'
include { FHIR_VALIDATE; FHIR_VALIDATION_SUMMARY } from '../../modules/local/fhir_validate'
include { FHIR_UPLOAD; FHIR_UPLOAD_WITH_API_KEY  } from '../../modules/local/fhir_upload'
include { asFlag; asInt                          } from './utils_params'

workflow FHIR {
    take:
    variants
    lineage
    coverage
    gene_map
    no_file

    main:
    ch_versions = channel.empty()
    ch_genomic_in = variants
        .map { meta, f -> [meta.id, meta, f] }
        .join(lineage.map { meta, f -> [meta.id, f] }, failOnMismatch: true, failOnDuplicate: true)
        .join(coverage.map { meta, f -> [meta.id, f] }, failOnMismatch: true, failOnDuplicate: true)
        .map { _id, meta, vjson, ljson, cjson -> [meta, vjson, ljson, cjson] }

    FHIR_GENOMIC(ch_genomic_in, gene_map)
    ch_versions = ch_versions.mix(FHIR_GENOMIC.out.versions.first())
    ch_genomic = FHIR_GENOMIC.out.json.map { _meta, json -> json }

    ch_bundles = channel.empty()
    if (params.patient_mapping || params.external_refs) {
        FHIR_LINK(
            ch_genomic.collect(),
            params.patient_mapping ? file(params.patient_mapping, checkIfExists: true) : no_file,
            params.external_refs ? file(params.external_refs, checkIfExists: true) : no_file
        )
        ch_bundles = FHIR_LINK.out.bundles.flatten()
        ch_versions = ch_versions.mix(FHIR_LINK.out.versions)
    }

    ch_uploadable = ch_bundles
    if (!asFlag(params.skip_fhir_validation)) {
        def batch_size = asInt(params.fhir_validation_batch_size)
        FHIR_VALIDATE(
            ch_genomic.mix(ch_bundles).toSortedList().flatMap { items -> items.collate(batch_size) },
            file(params.fhir_validator),
            file("${projectDir}/assets/fhir", checkIfExists: true)
        )
        FHIR_VALIDATION_SUMMARY(FHIR_VALIDATE.out.result)
        FHIR_VALIDATION_SUMMARY.out.summary.collectFile(
            name: 'validation_summary.tsv',
            keepHeader: true,
            sort: { f -> f.text },
            storeDir: "${params.outdir}/fhir/validation"
        )
        ch_versions = ch_versions.mix(
            FHIR_VALIDATE.out.versions.first(),
            FHIR_VALIDATION_SUMMARY.out.versions.first()
        )
        ch_uploadable = FHIR_VALIDATION_SUMMARY.out.passed
            .flatten()
            .filter { f -> f.name.endsWith('.bundle.fhir.json') }
    }

    if (params.fhir_server_url) {
        if (asFlag(params.fhir_upload_api_key)) {
            FHIR_UPLOAD_WITH_API_KEY(ch_uploadable)
            ch_versions = ch_versions.mix(FHIR_UPLOAD_WITH_API_KEY.out.versions.first())
        } else {
            FHIR_UPLOAD(ch_uploadable)
            ch_versions = ch_versions.mix(FHIR_UPLOAD.out.versions.first())
        }
    }

    emit:
    genomic  = FHIR_GENOMIC.out.json
    bundles  = ch_bundles
    versions = ch_versions
}
