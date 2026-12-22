# Testing and test scope

The repository's offline acceptance suite and executed stub/fixture tests.


```bash
bash test/run.sh
```

Runs `validate` + `lint` (warnings acceptable, errors not) + `dry-run` +
debug checks against `main.oxoflow`, including the single-cell path (all
`split_sc_bam_sinto`/`split_sc_bam`/`merge_sc_bams`/`coverage_sc` instances
in the default dry-run, `sc_enabled=false sc_groups=` disabling the sc chain
and removing sc inputs from track consumers, sinto invoked exactly once per
sample with no sinto/index in the per-group `split_sc_bam` publishers, the
declared `sc_bams/<sample>/<group>.bam` output contract and `merge_sc_bams`
exact `config.sc_samples` input list), strict-shell/stale-clearing assertions
for every rule shell, the `plot_enabled=true` opt-in plan with gene-named
`Tmem26` and region `chr1-1000-2000` pair instances, IGV and
`env_export_*` opt-in plans, and `python3 -m unittest` (`test/test_scripts.py`:
numeric annotation/hub/config assertions, `config_export` parity plus a
simulated Python-without-`tomllib` run and Python 3.8 syntax guard,
plain+gzip and malformed BED handling, duplicate-gene/negative-start tests
and mutations, stale-link cleanup, bulk/sc group-disjointness config guard,
conda pin audit, pip-lock hash/Requires-Dist closure and mutation checks,
container-directive sweep; plus `test/test_script_linking.py`: defensive
static script-linking heuristic and regression/mutation tests for the
explicitly tested classes only (not a complete POSIX shell parser):
listed interpreter option handling (incl. Ruby `-K`/`-F`, Perl
`-M`/`-I`, PHP `-d`/`-f`/`--file`, gawk `-f`/`--file`/`-i`/`--include`),
listed wrapper prefixes (incl. `/usr/bin/time` `-o`/`-f`), tested stdin
heredoc/here-string/redirection/pipe cases, tracked literal `SDIR=scripts`
resolution vs dynamic suffix/prefix forms, nested substitutions/quoted
splices, recursive tested `bash -c`/`sh -c`/`eval` code and transitive
chains; safe inline/non-script/literal forms stay unflagged, while shell
constructs outside this tested matrix are out of scope; core guarantee is
literal declared shipped-rule scripts plus `validate`/`lint`/dry-run and
real-engine `--workdir` tests; and `test/test_export_config_toml.py`:
differential valid/invalid TOML matrices against `tomllib` (including
lone-CR/CRLF CLI cases), a real pre-3.11 interpreter run when available,
`workflow_bulk_samples`/`--bulk-samples`, `resolve_runtime_bulk_samples`/
`--runtime-bulk-samples`, `workflow_sc_group_names`/`--sc-group-names`
explicit/runtime-source and fail-closed overlap/duplicate tests, and mutation
checks that reintroduce the former silent-drop/corruption/duplicate-overwrite/
lax-underscore/newline-translation bugs). `test/run_rules.py` also renders
extra `[[sample_groups]]` entries, multiple groups/pairs, pair-ID==bulk-sample
overlap workflows, runtime all-pair sheets, targeted sc overwrite cases, and
runtime sample-list overrides, and executes the bulk/sc collision guards
(pair IDs in the baseline rendered samples_list are not bulk samples, but an
sc_group or bulk sample equal to a pair ID fails closed; guard removal, the
old cohort-only guard, the old samples_list-minus-pairs subtraction guard,
the old static-only helper call, and restoring the old baseline set-equality
shortcut overwrite the shared sentinels or leak pair-ID outputs and fail the
suite). `test/engine_workdir_checks.py` runs the real engine on a temporary
system-environment copy with fresh external `--workdir`s: targeted
`merge_sc_bams`/`coverage_sc`/`coverage_sc_sc_group_g1` runs must link
`main.oxoflow` and `scripts/export_config.py` (plus representative
`config_export`/`annotate_genes`/`ucsc_hub` script rules and an
undeclared-script mutation); runtime `--samples` forms (`+@sheet`, `@sheet`,
separate/comma arguments, explicit filters, `ready`, plain/missing sheet
fail-closed, pair-name ambiguity, all-pair sheets in multiple orders, and
targeted sc pair-group overwrite) must preserve seeded sentinels and avoid
pair-ID bulk outputs on collision, and run normally when non-colliding, with
old-static-helper, baseline-shortcut, and bulk-guard mutations detected.

`test/check_env_solve.py --offline` deterministically audits every env spec:
exact conda pins, pip `--require-hashes` requirements matching
`envs/<stem>-pip-lock.txt`, and every pip `Requires-Dist` satisfied by an
exact conda pin. The default run then performs a linux-64
`conda create --dry-run` solve for every `envs/*.yaml` spec (verifying exact
direct pins appear in the solved LINK set; skipped honestly only when conda
or network is unavailable).

`python3 test/run_rules.py` then executes the rendered rule shells in a
private scratch directory with deterministic stub tools (samtools,
bamCoverage, gtracks, create_report, sinto, conda) — covering every rule,
including the gated `plot_tracks` (both pairs), `make_bed`,
`igv_report` (`igv_report_enabled=true`) and `env_export_*` branches —
with numeric output assertions, failure injection, rerun/stale-output tests,
sample-removal/stale-`sc_bams` and duplicate-gene mutation-sensitivity checks
(reverting the exact `config.sc_samples` list to a broad glob, the pair/sample
separation, the bulk/sc collision guard (removal, the old cohort-only check,
the old fragile samples_list-minus-pairs subtraction guard, or ignoring
runtime samples_list/pairs_list), `-p {threads}`
on bamCoverage, strict
IGV shell, coverage validation or stale-link cleanup makes the suite fail). **Executed evidence here is stub/fixture-level, not a live
run with real deepTools/gtracks/igv-reports/sinto/conda environments.**
Expects `oxo-flow` on `PATH` (or set `OXO=/path/to/oxo-flow`); CI runs the
same script on every push with the pinned oxo-flow v0.36.1 release asset.
