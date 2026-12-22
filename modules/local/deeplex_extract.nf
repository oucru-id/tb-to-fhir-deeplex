process DEEPLEX_EXTRACT {
    tag "${meta.id}"
    label 'process_single'
    conda "conda-forge::python=3.12"
    container "quay.io/biocontainers/python:3.12.12"

    input:
    tuple val(meta), path(deeplex_xlsx)

    output:
    path "variants/*.variants.json", emit: variants
    path "lineage/*.lineage.json",   emit: lineage
    path "coverage/*.coverage.json", emit: coverage
    path "extraction_summary.tsv",   emit: summary
    path "versions.yml",             emit: versions

    script:
    """
    deeplex_extract.py \\
        --input "${deeplex_xlsx}" \\
        --outdir . \\
        --resistance_calling '${params.resistance_calling}' \\
        --coverage_min_depth ${params.coverage_min_depth} \\
        --coverage_min_breadth ${params.coverage_min_breadth}

    cat <<-END_VERSIONS > versions.yml
    "${task.process}":
        python: \$(python3 --version | sed 's/Python //')
        resistance_calling: ${params.resistance_calling}
    END_VERSIONS
    """

    stub:
    """
    mkdir -p variants lineage coverage
    echo '{"sample_id": "${meta.id}", "variants": [], "resistant_drugs": []}' > variants/${meta.id}.variants.json
    echo '{"sample_id": "${meta.id}", "lineage": "unknown"}' > lineage/${meta.id}.lineage.json
    echo '{"sample_id": "${meta.id}", "coverage_assessed": false, "drugs": {}}' > coverage/${meta.id}.coverage.json
    printf 'sample_id\\tfhir_id\\tacceptability\\tvariants\\tresistant_drugs\\tlineage\\tmixed_infection\\tassessable_drugs\\tsource_file\\n' > extraction_summary.tsv
    printf '%s\\t%s\\t+++\\t0\\t\\tunknown\\tno\\t0\\t%s\\n' "${meta.id}" "${meta.id}" "${deeplex_xlsx}" >> extraction_summary.tsv
    printf '"%s":\\n    python: stub\\n' "${task.process}" > versions.yml
    """
}
