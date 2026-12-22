include { asFlag } from '../../subworkflows/local/utils_params'

process FHIR_LINK {
    label 'process_single'
    conda "conda-forge::python=3.12"
    container "quay.io/biocontainers/python:3.12.12"

    input:
    path genomic_bundles, stageAs: 'genomic/*'
    path patient_mapping
    path external_refs

    output:
    path "bundle/*.bundle.fhir.json", emit: bundles, optional: true
    path "bundle/link_summary.tsv",   emit: summary
    path "versions.yml",              emit: versions

    script:
    def args = []
    if (patient_mapping.name != 'NO_FILE') args << "--patient_mapping ${patient_mapping}"
    if (external_refs.name != 'NO_FILE')   args << "--external_refs ${external_refs}"
    if (asFlag(params.require_mapping))    args << "--require_mapping"
    if (params.identifier_system_base)     args << "--identifier_system_base '${params.identifier_system_base}'"
    """
    link_fhir_bundle.py \\
        --genomic genomic/*.json \\
        --fhir_profile ${params.fhir_profile} \\
        --bundle_request_method ${params.bundle_request_method} \\
        --outdir bundle \\
        ${args.join(' ')}

    cat <<-END_VERSIONS > versions.yml
    "${task.process}":
        python: \$(python3 --version | sed 's/Python //')
    END_VERSIONS
    """

    stub:
    """
    mkdir -p bundle
    printf 'fhir_id\\tstatus\\tbundle\\n' > bundle/link_summary.tsv
    for f in genomic/*.genomic.fhir.json; do
        id=\$(basename "\$f" .genomic.fhir.json)
        echo '{"resourceType": "Bundle", "type": "transaction", "entry": []}' > "bundle/\${id}.bundle.fhir.json"
        printf '%s\\tlinked\\t%s.bundle.fhir.json\\n' "\$id" "\$id" >> bundle/link_summary.tsv
    done
    printf '"%s":\\n    python: stub\\n' "${task.process}" > versions.yml
    """
}
