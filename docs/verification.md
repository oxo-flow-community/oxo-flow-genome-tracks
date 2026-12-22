# Verification notes

Historical status and real-tool verification scope for oxo-flow-genome-tracks.
These are maintainer records; see the README for user instructions.

## Status history

The default bulk path (`merge_bams` → `coverage` → `annotate_genes` →
`ucsc_hub` + exports) was previously exercised end-to-end with real tools on
the fixture BAMs. The original single-stage
single-cell chain (`split_sc_bam` → `merge_sc_bams` → `coverage_sc`) was
exercised end-to-end on a Linux workstation — the sinto env built, `coverage_sc`
exited 0 with the fixture BAMs (fixtures already on disk; sinto needs a `CB`
tag per read — the generated BAMs have it), and the run's fixes (index
fixture BAMs, `setuptools` + `samtools` pins in the sinto env (now exact:
setuptools 80.9.0 / samtools 1.18 with python 3.10.8, the linux-64 solvable
combination),
header-only-BAM fallback, `plot_enabled` gate) were incorporated.
The two-stage split (`split_sc_bam_sinto` → `split_sc_bam`, fixing
the concurrent-sinto/index race) is validate/lint/dry-run/debug verified
on oxo-flow 0.35.1/0.36.1 and executed with deterministic sinto/samtools
stubs (2026-12-19) but has **not** yet been run with real sinto. The
remaining DRAFT items are the IGV report (`envs/igv_reports.yaml` not built
yet), real `gtracks` plotting, and the env_export real-env builds (mechanics
exercised with conda 26.1.1). The opt-in plot_tracks, make_bed,
igv_report and env_export_* shells are executed and mutation-tested against
stubs/fixtures in `test/run_rules.py`; that is not a substitute for a real-tool run. The later surface changes (portable `config_export` TOML fallback, `-p {threads}` bamCoverage, explicit/runtime reconciled bulk-sc collision guards on both bulk and sc rules, declared script inputs for external `--workdir` source linking, `pairs_list` template default) are validate/lint/dry-run, stub-mutation and real-engine sandbox verified but were not re-run end-to-end. Remaining real-tool verification scope: run the two-stage sc split
(`oxo-flow run main.oxoflow -t coverage_sc`) on a Linux host with conda;
build `envs/igv_reports.yaml` and run `-t igv_report igv_report_enabled=true`;
run `plot_enabled=true` with real gtracks; and run
`-t env_export_pygenometracks env_export_enabled=true` to verify the resolved
YAML lands in `results/genome_tracks/envs/`.
