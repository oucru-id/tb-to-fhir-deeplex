process SAMPLE_REPORT {
    tag "${meta.id}"
    label 'process_single'
    conda "conda-forge::python=3.12"
    container "quay.io/biocontainers/python:3.12.12"

    input:
    tuple val(meta), path(variants_json), path(lineage_json), path(coverage_json)

    output:
    tuple val(meta), path("${meta.id}.summary_report.txt"), emit: report
    path "versions.yml",                                    emit: versions

    script:
    """
    generate_sample_report.py \\
        --variants_json ${variants_json} \\
        --sample_id '${meta.id}' \\
        --lineage_json ${lineage_json} \\
        --coverage_json ${coverage_json} \\
        --output_dir .

    cat <<-END_VERSIONS > versions.yml
    "${task.process}":
        python: \$(python3 --version | sed 's/Python //')
    END_VERSIONS
    """

    stub:
    """
    echo "stub report for ${meta.id}" > ${meta.id}.summary_report.txt
    printf '"%s":\\n    python: stub\\n' "${task.process}" > versions.yml
    """
}
