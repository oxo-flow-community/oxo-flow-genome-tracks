# oxo-flow-genome-tracks — Genome browser tracks: coverage, gene plots and UCSC hub

<!-- oxo-flow-badges:start -->
[![oxo-flow](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/oxo-flow-community/oxo-flow-community.github.io/status/badges/oxo-flow-genome-tracks-rating.json&cacheSeconds=300)](https://oxo-flow-community.github.io/status/)
[![live](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/oxo-flow-community/oxo-flow-community.github.io/status/badges/oxo-flow-genome-tracks-live.json&cacheSeconds=300)](https://oxo-flow-community.github.io/status/)
[![upstream](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/oxo-flow-community/oxo-flow-community.github.io/status/badges/oxo-flow-genome-tracks-upstream.json&cacheSeconds=300)](https://oxo-flow-community.github.io/status/)
<!-- oxo-flow-badges:end -->

> ⇄ Official port of [`epigen/genome_tracks`](https://github.com/epigen/genome_tracks) @ `v2.0.5` — same tools, same versions, same commands. Part of the [oxo-flow-community catalog](https://oxo-flow-community.github.io/); see the [site audit](https://oxo-flow-community.github.io/about/audits/genome-tracks-2026-08/).

[![CI](https://github.com/oxo-flow-community/oxo-flow-genome-tracks/actions/workflows/ci.yml/badge.svg)](https://github.com/oxo-flow-community/oxo-flow-genome-tracks/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)

Turn aligned BAM files (RNA-seq, ATAC-seq or any aligned/mapped data) into
publication-ready genome browser tracks. BAM files are merged per experimental
group with `samtools merge` and indexed; per-group coverage is computed with
deepTools `bamCoverage` into bigWig files (RPGC-normalized by default); genome
tracks per gene or genomic region — with isoform-aware layout, configurable
colors, axis and width — are plotted with the `gtracks` wrapper for
pyGenomeTracks; and a UCSC genome browser track hub is generated so all tracks
can be shared online. You get merged, indexed BAMs, bigWig coverage files,
per-gene/per-region track plots, and a UCSC track hub.

Additional modes are ported (upstream v2.0.5 parity):
- **Single-cell mode** (`sc_enabled`; the original single-stage chain was
  live-verified 2026-08-23, while the two-stage split race fix below is
  validate/lint/dry-run verified and executed with deterministic sinto/samtools
  stubs in `test/run_rules.py`, not yet live-run with real sinto):
  sc samples are declared with a BAM + 2-column barcode TSV (`sc_bam_dir` /
  `sc_metadata`); sinto `filterbarcodes` splits each sc BAM once per sample
  into per-group BAMs (staged under `sc_sinto/<sc_sample>/`, then published
  as `sc_bams/<sc_sample>/<sc_group>.bam`), the per-group BAMs are merged and
  covered exactly like bulk groups, and the sc groups join the same plots and
  hub.
- **Genome track plots** (`plot_enabled`, off by default in the mini fixture
  config; upstream always plots): `plot_tracks` runs gtracks/pyGenomeTracks
  per `[[pairs]]` gene/region using the bigWigs of the actual track groups
  (`config.samples_cohort` bulk groups + `config.sc_groups`, never the
  engine-derived `config.samples_list` which also contains pair IDs). The
  executed fixture test covers `plot_enabled=true` for both a genomic region
  and the multi-isoform gene `Tmem26` with a deterministic gtracks stub.
- **IGV report** (`igv_report_enabled`, off by default — deactivated upstream
  at v2.0.5): `make_bed` + `igv_report` build a self-contained `igv-report.html`
  of all merged BAMs (bulk + sc track groups) over the annotated gene regions
  with igv-reports `create_report`. Never in the default graph; opt in with
  `igv_report_enabled = true` and `-t igv_report`. **DRAFT**: the real
  `envs/igv_reports.yaml` environment has not been built here; the shell is
  executed with a deterministic `create_report` stub including
  success/failure/rerun and stale-output tests.
- **Conda env export** (`env_export_enabled`, off by default — upstream runs
  `env_export` in `rule all`, the port keeps it opt-in so the default graph is
  unchanged): `env_export_pygenometracks` / `env_export_sinto` /
  `env_export_igv_reports` run the upstream `conda env export` shell inside
  the env each rule declares, writing the resolved environment (versions +
  builds) to `results/genome_tracks/envs/*.yaml`. The checked-in `envs/*.yaml`
  serve the same reproducibility role, so these rules are documentation-only;
  they need the conda runtime and built envs. **DRAFT**: mechanics were
  live-verified with conda 26.1.1, but the three real env builds are not yet
  run; the hardened shell is executed with a conda stub in `test/run_rules.py`.

## Installation

### 1. Install oxo-flow

Requires **oxo-flow >= 0.36.1** (tested with, and CI pinned to, the v0.36.1 release). Release binary (recommended, checksum-verified):

```bash
curl -fL -o oxo-flow.tar.gz \
  https://github.com/Traitome/oxo-flow/releases/download/v0.36.1/oxo-flow-v0.36.1-x86_64-unknown-linux-gnu.tar.gz
echo "bd5bd067a211aea105c5c8ddb33ab4e17fa243f7a1b9669b13aed504775b158f  oxo-flow.tar.gz" | sha256sum -c -
tar xzf oxo-flow.tar.gz
sudo mv oxo-flow /usr/local/bin/
```

Alternatively via conda: `conda install -c bioconda oxo-flow-cli` (note: the
conda package may lag behind releases; other platform binaries are available
on the [releases page](https://github.com/Traitome/oxo-flow/releases)).

### 2. Get this workflow

```bash
git clone https://github.com/oxo-flow-community/oxo-flow-genome-tracks.git
cd oxo-flow-genome-tracks
```

### 3. Requirements

Derived from `main.oxoflow`:

- **Reference data (user-provided)** — point the `[config]` block of
  `main.oxoflow` at your files:
  - BAM files per group at `<bam_dir>/<group>/*.bam` (e.g.
    `test/fixtures/bams/untreated/*.bam`). Input BAMs need no index —
    `merge_bams` produces merged, indexed BAMs (`samtools merge` + `samtools index -b`).
  - A sample annotation CSV with a `group` column (`sample_annotation`, e.g.
    `test/fixtures/annotation.csv`); the group values are the fan-out unit for
    merging, coverage and the hub.
  - A gene list CSV with `gene_region,ymax` columns (`gene_list`, e.g.
    `test/fixtures/genes.csv`) — one gene symbol or `chr:start-end` region per row.
  - A genome BED for gene annotation (`genome_bed`, e.g.
    `test/fixtures/genome_bed/ref.bed.gz`; the shipped/expected layout is the
    12-column UCSC BED, and the script accepts plain or gzipped text with
    `#`/`track`/`browser` headers and blank lines skipped; malformed records
    fail with a clear nonzero error). No genome FASTA or annotation GTF is
    required: genes are annotated from the BED, and bamCoverage normalizes
    via the built-in `--effectiveGenomeSize` (default config is mm10,
    `2407883318`).
- **Single-cell data (optional)** — one aligned BAM per sc sample at
  `<sc_bam_dir>/<sc_id>.bam`, each read carrying a `CB` cell-barcode tag, plus
  one 2-column barcode TSV (`barcode<TAB>group`, no header) per sample at
  `<sc_metadata>/<sc_id>.tsv`. The unique group values of TSV column 2 become
  the sc groups and must be declared in `config.sc_groups` (and in
  `[[values]] sc_group`). `sc_enabled = false` removes the sc rules from the
  graph entirely. Single-cell group names must be disjoint from bulk group
  names: `merge_bams`/`merge_sc_bams` share `merged_bams/` and
  `coverage`/`coverage_sc` share `bigWigs/`, so both sides fail closed
  before creating or deleting shared outputs. The guards reconcile the
  workflow's explicit `[[sample_groups]]`/`[[pairs]]` declarations with the
  engine-rendered runtime `config.samples_list`/`config.pairs_list`
  (`export_config.py --runtime-bulk-samples`): baseline declarations yield
  explicit bulk names only in the engine's canonical baseline order (sorted
  union by default, declaration order for `ready`/explicit full filters);
  runtime `--samples` sheets/filters (`+@sheet`, `@sheet`, comma lists,
  explicit names, `first:N`, `ready`) are authoritative; pair_id/bulk-sample
  overlaps -- including a sheet that adds **all** declared pair IDs so its
  rendered name set equals the baseline union -- duplicate identifiers,
  undeclared runtime pair IDs, and non-enumerable discovery sources fail
  closed. A per-bulk-sample `validate_bulk_samples` rule is a dependency of
  all guarded bulk/sc rules: it rejects any selected bulk sample equal to a
  pair ID or colliding with an sc group (and `--sc-group-names` rejects
  `sc_group` equal to a pair ID), so targeted runs (`-t merge_sc_bams`) and
  full runs fail before any shared output is touched. The bulk guards
  compare `{sample}` with the emitted/declared sc groups
  (`export_config.py --sc-group-names`, `[[values]] sc_group` +
  `config.sc_groups`) and are skipped when `sc_enabled=false`. All
  script-using rules declare `scripts/...` (and the guard rules declare
  `main.oxoflow`) as inputs so external `--workdir` targeted runs
  source-link helper scripts even when invoked inside `$()`; a static guard
  sweeps the whole workflow for undeclared script references. It parses shell
  commands and applies fail-closed rules to script positions. Interpreter
  commands (`python`/`python3`, `bash`/`sh`/`zsh`/`dash`/etc., `Rscript`,
  `perl`/`ruby`/`node`/`php`/`lua`/`julia`, `awk`/`gawk` `-f`/`--file`,
  `source`/`.`) use per-interpreter option tables to locate the positional
  script-file argument: Python `-c`/`-m`; shell clustered `-c` (and `-s`
  stdin mode); Perl `-e`/`-E`; Ruby `-e`; Node `-e`/`-p`/`--eval`/`--print`;
  PHP `-r` inline vs `-f`/`--file` script; Rscript `-e`/`--expr` vs
  `--file`; awk/gawk `-f`/`--file` (attached `-fFILE`, `--file=FILE`, or
  separate); Lua/Julia `-e`. Option arguments (`-Mmodule`, `-Ipath`,
  `-Kcode`, `-dkey=val`, Ruby `-E`/`-K`, Python `-W`/`-X`, Node `-r`/`-C`,
  etc.) are skipped explicitly; arbitrary option letters such as `e` are
  never mistaken for inline execution. Interpreter script arguments and
  direct executable script command words must be fully literal paths
  resolving to declared rule inputs, except that a fully literal tracked
  scripts-directory assignment (`SDIR=scripts`/`scripts/`/`./scripts`) plus a
  purely literal concatenation resolves literally (e.g. `SDIR=scripts;
  python3 "$SDIR/helper.py"`, `"$SDIR/helper".py`, `"${SDIR}helper.py"`); any
  remaining shell expansion (`$VAR`, `${...}`, `$(...)`, backticks), glob
  (`*`, `?`, `[]`, POSIX classes), quote-adjacent variable splice,
  partial/globbed extension, variable-carried prefix + extension
  (`P=scripts/helper; python3 $P.py`), or unresolved assignment-derived
  content in that script position is unresolved dynamic with a best-effort
  preview. Supported shell-wrapper prefixes (including absolute paths,
  `env`/`env -S` re-splitting, `timeout` signal/kill-after/duration options,
  `sudo` option maps, `nice`, `nohup`, `stdbuf`, `ionice`, `command`, `exec`,
  `time`, `builtin`, `xargs`) are unwrapped so the wrapped interpreter or
  script is checked; shell `bash -c`/`sh -c` and `eval` code is recursively
  analyzed. An interpreter reading its program from stdin (heredoc,
  here-string, `<` redirection, or a pipeline) with no script argument and
  no inline-code option fails closed as unresolved stdin interpreter input;
  heredoc bodies are skipped as shell commands. Fully literal script paths
  must be declared inputs; fully literal non-script files under `scripts/`
  (e.g. `README.md`) are allowed when not used as a script argument.
  Non-script options, arguments and data paths (e.g. `--outdir $OUT`,
  `--threads $T`, data globs, `$(date).log`) are not treated as script
  invocations even when they contain literal or dynamic script-extension
  names; only interpreter script positions and direct script-like command
  words are checked (dynamic script-like command words outside `scripts/`,
  e.g. `$(pwd)/helper.py`, are flagged fail-closed).
  Extracted shells outside a workflow tree fall back to the
  rendered `samples_list`/`pairs_list` rules: overlap is accepted only for
  the canonical sorted baseline union; any other overlap (including all-pair
  runtime sheets) fails closed, runtime overrides without overlap are used
  as the bulk set, and `sc_group` equal to a pair ID fails closed.
- **Compute** — up to 4 CPUs / 4 GB per rule: `merge_bams`/`coverage`
  (samtools / bamCoverage) and their sc variants (`split_sc_bam_sinto` sinto,
  `merge_sc_bams`, `coverage_sc`) run with `threads = 4` / `4000M`; the
  per-group `split_sc_bam` publishing step needs 1 CPU / 1 GB; all other
  rules need 1 CPU / 1 GB — except `igv_report`, which is pinned to the
  upstream 8000 MB minimum (`igv_report_memory`, static — oxo-flow resources
  cannot express upstream's dynamic `max(2 * size_mb, 8000)`).
- **Tools** — conda environments with exactly pinned direct dependencies,
  declared per rule in `main.oxoflow` (`[rules.environment]`):
  `envs/pygenometracks.yaml` pins samtools 1.19.2, deepTools 3.5.5,
  pyGenomeTracks 3.8, python 3.10.13, pip 24.0, plus gtracks' direct
  runtime/Requires-Dist dependencies seaborn 0.12.2, pybedtools 0.10.0,
  gff2bed 1.0.3 and pytest 8.3.5 (deeptools/pyGenomeTracks are already
  conda-pinned; pytest satisfies pyGenomeTracks' Python Requires-Dist under
  pip --require-hashes), and
  installs gtracks 1.12.6 via pip in hash-checking mode
  (`--require-hashes`, wheel + sdist sha256 hashes in
  `envs/pygenometracks-pip-lock.txt`) so no unpinned transitive Python
  distribution is resolved;
  `envs/sinto.yaml` pins sinto 0.10.0, setuptools 80.9.0, samtools 1.18 and
  python 3.10.8 (sc split; sinto 0.10.0 needs pysam <0.21 whose linux-64
  builds pair with openssl 1.1.1w / python 3.10.8, not samtools 1.19.2 /
  python 3.10.13); `envs/igv_reports.yaml` pins igv-reports 1.14.1 /
  python 3.8.19 / pysam 0.22.0 (IGV report, opt-in only; python 3.8.20
  conflicts with pysam 0.22.0 via libzlib). Conda/mamba is required at
  runtime to build the environments; the helper rules (`annotate_genes`,
  `ucsc_hub`, `config_export`, and the shell+helper `validate_bulk_samples`)
  need only a system `python3` (stdlib, Python 3.8+ syntax). `config_export` uses the stdlib `tomllib` on Python 3.11+ and
  otherwise falls back to an embedded stdlib-only TOML reader (Python 3.8+
  syntax) that parses the supported TOML constructs faithfully — tables and
  arrays of tables, quoted/dotted keys, inline tables, basic/literal/multiline
  strings with escapes, arrays, strict number/underscore rules, booleans and
  dates/times — and **fails closed** with a clear line/column error on
  invalid TOML instead of silently dropping or corrupting values. The
  fallback opens workflow files with `newline=""` so lone CR is rejected
  exactly like `tomllib` (not translated by universal newlines). It is
  differential-tested against `tomllib` (valid and invalid matrices
  including lone-CR/CRLF cases, plus a real pre-3.11 interpreter when
  available) and by simulated missing `tomllib` runs, so it also works on
  Ubuntu 20.04/22.04 system Python 3.8/3.10. The same script provides
  `--bulk-samples WORKFLOW` (explicit bulk sample names, failing closed on
  pair/bulk overlaps, duplicate identifiers, or non-enumerable discovery
  sources `sample_groups_file`, `sample_pattern`, `pairs_file`,
  `pairs_pattern`), `--runtime-bulk-samples WORKFLOW SAMPLES_LIST
  PAIRS_LIST` (reconciles declared and engine-rendered runtime lists in
  canonical baseline order, accepting authoritative `--samples`
  overrides/filters and failing closed on any non-baseline runtime
  pair/sample overlap or undeclared pair IDs), and `--sc-group-names
  WORKFLOW` (emitted/declared sc track groups for the bulk/validation guards;
  fails closed on an sc_group colliding with a pair ID).
  `test/test_scripts.py` audits every env spec for unpinned direct
  dependencies and pip-lock mutations; `test/check_env_solve.py --offline`
  deterministically audits every pip lock's hashes and Requires-Dist closure
  against exact conda pins, and the default run additionally performs a
  linux-64 `conda create --dry-run` solve for every env spec (skipped honestly
  only when conda or network is unavailable). CI installs the pinned
  oxo-flow v0.36.1 release asset with its SHA-256 checksum.
- **Disk** — results land under `results/genome_tracks/`; merged BAMs plus
  per-group bigWigs are the main outputs, modest in size for typical groups
  (plus tiny `guard/{sample}.ok` validation markers from
  `validate_bulk_samples`).

## Usage

```bash
# 1. install oxo-flow (see Requirements)
# 2. prepare data: BAMs under <bam_dir>/<group>/*.bam + annotation.csv +
#    genes.csv + genome BED (see test/fixtures/ and config/README.md upstream)
# 3. preview the plan
oxo-flow dry-run main.oxoflow
# 4. run
oxo-flow run main.oxoflow -j 8
# 5. run a subset (one group)
oxo-flow run main.oxoflow --samples first:1
# runtime sample sheets/filters are authoritative (`+@sheet.tsv` append,
# `@sheet.tsv` replace, comma lists, explicit names, `first:N`, `ready`); a
# runtime bulk sample colliding with a single-cell group, or a pair/sample
# ambiguity, fails closed before shared outputs are touched
# 6. single-cell mode (sc_enabled, on by default): per-group sinto split +
#    merge + coverage of the sc groups. When disabling sc (sc_enabled=false),
#    also clear sc_groups (sc_groups=) so track consumers do not expect
#    single-cell bigWigs/BAMs that the disabled rules never produce.
oxo-flow run main.oxoflow -t coverage_sc
# plot_tracks (gene/region gtracks plots) is opt-in here (plot_enabled=false
# by default in the mini fixture config): bigWigs come from the bulk + sc
# track groups, while [[pairs]] supplies the gene/region targets.
oxo-flow run main.oxoflow -t plot_tracks plot_enabled=true
# 7. IGV report (opt-in, deactivated by default like upstream; DRAFT env)
oxo-flow run main.oxoflow -t igv_report igv_report_enabled=true
# 8. conda env export docs (opt-in, off by default — upstream runs env_export
#    in rule all; the checked-in envs/*.yaml serve the same role)
oxo-flow run main.oxoflow -t env_export_pygenometracks env_export_enabled=true
```

Results land under `results/genome_tracks/`: `merged_bams/` (bulk + sc),
`bigWigs/` (+ UCSC hub), `sc_bams/<sc_sample>/` (per-group splits; staged once per sample under `sc_sinto/<sc_sample>/`), `tracks/{gene|region}.pdf`,
`igv-report.html` (opt-in), `configs/`, `genes_annotated.tsv`.

Configuration: all settings live in the `[config]` table of `main.oxoflow` —
`project_name`, `result_path`, `sample_annotation`, `bam_dir`, `gene_list`,
`genome_bed`, `bamCoverage_parameters` (default `--binSize 10
--normalizeUsing RPGC --effectiveGenomeSize 2407883318` for mm10; the rules
append `-p {threads}` — 4 CPUs — which overrides upstream's `-p max` so a job
cannot oversubscribe its allocation),
`track_colors` (comma-joined `group=#hex`, `#000000` default), `x_axis`,
`width`, `base_buffer`, `file_type`; single-cell keys `sc_enabled`,
`sc_bam_dir`, `sc_metadata`, `sc_groups`; IGV keys `igv_report_enabled`,
`igv_report_memory` (informational mirror of the rule's fixed 8000M);
env-export key `env_export_enabled` (opt-in, default off — the three
`env_export_*` rules write `results/genome_tracks/envs/*.yaml`). `sc_samples`
is the comma-separated list of single-cell sample ids used by
`merge_sc_bams` to build exact per-sample inputs (keep in sync with
`[[values]] sc_sample`; like `sc_groups`, this explicit list keeps stale
`sc_bams/<removed>/` directories out of merges).
Group fan-out is declared in `[[sample_groups]]` (bulk; the `cohort` entry is
exposed by the engine as `config.samples_cohort`) and `[[values]]`
`sc_sample` × `sc_group` (single-cell; the track group list is
`config.sc_groups`), and per-gene/region fan-out in `[[pairs]]` (pair IDs
must appear in the gene list; they are plot targets only and never
bigWig/BAM inputs). Keep the annotation CSV, gene list, genome BED, metadata
TSVs and BAMs in sync with those tables and `config.bam_dir`. The engine
re-consolidates `config.samples_list` from `[[sample_groups]]` and
`[[pairs]]` IDs (plus any `sample_pattern` samples), so it includes pair
IDs; track consumers
(`plot_tracks`, `ucsc_hub`, `igv_report`) expand over
`config.samples_cohort` and `config.sc_groups` instead and never
`config.samples_list`. When `sc_enabled=false`, clear `sc_groups` as well
(`sc_groups=`) so those consumers only wait for bulk outputs. Keep
single-cell group names disjoint from bulk group names: `merge_sc_bams`/
`coverage_sc` intentionally share the upstream `merged_bams/` and `bigWigs/`
namespaces with `merge_bams`/`coverage`, so an overlapping name would make
two rules write the same output path. The engine expands bulk `{sample}`
rules over **every** `[[sample_groups]]` entry (not only `cohort`) and
runtime `--samples` sheets/filters can add or select further bulk samples,
so the guards reconcile declarations with the engine-rendered runtime sample
lists:
- `validate_bulk_samples` expands over every selected bulk sample (including
  runtime-sheet groups) and is a `depends_on` of `merge_bams`, `coverage`,
  `merge_sc_bams`, and `coverage_sc` (`main.oxoflow` +
  `scripts/export_config.py` declared inputs). It fails closed before any
  guarded rule runs when `{sample}` is a configured pair ID (runtime
  `samples_list`/`pairs_list` overlap is ambiguous) or collides with an
  emitted/declared sc group (helper `--sc-group-names`, skipped when
  `sc_enabled=false`); otherwise it writes a small
  `results/genome_tracks/guard/{sample}.ok` marker. This makes targeted sc
  and bulk runs as well as full runs fail closed for any runtime sheet that
  adds pair IDs, regardless of sheet order or name-set equality.
- sc rules (`merge_sc_bams`, `coverage_sc`) declare `main.oxoflow` and
  `scripts/export_config.py` as inputs, reject `{sc_group}` equal to a
  configured pair ID before any `mkdir`/`rm`, and call
  `export_config.py --runtime-bulk-samples main.oxoflow "$all_samples"
  "$pair_ids"` before any `mkdir`/`rm`. Baseline declarations in canonical
  engine order (sorted union, or declaration order for `--samples ready`) yield
  the explicit bulk names from `[[sample_groups]]`; runtime
  overrides/filters yield the rendered `samples_list` as authoritative bulk
  samples; any other overlap with declared/runtime pair IDs is ambiguous and
  fails closed even when the rendered name set equals the baseline union;
  `[[pairs]]` pair_id/bulk overlaps, duplicate sample/group/pair IDs,
  undeclared runtime pair IDs, and non-enumerable discovery sources
  (`sample_groups_file`, `sample_pattern`, `pairs_file`, `pairs_pattern`) all
  fail closed. A `[[sample_groups]]` entry whose sample ID equals a pair ID or
  an sc_group equal to a pair ID is rejected rather than silently subtracted.
- bulk rules (`merge_bams`, `coverage`) declare `main.oxoflow` and
  `scripts/export_config.py` as inputs (the merge shell filters those guard
  inputs out of its BAM list), reject a runtime `{sample}` equal to a
  configured pair ID, compare `{sample}` against `export_config.py
  --sc-group-names main.oxoflow` (emitted `[[values]] sc_group` names plus
  `config.sc_groups`), and fail closed before any deletion; when
  `sc_enabled=false` the sc-group guard is skipped because the sc rules are
  gated off.
- extracted shells outside a workflow tree (no `main.oxoflow`/scripts) fall
  back to the rendered lists: overlap is accepted only when the rendered
  `samples_list` is exactly the canonical lexicographically sorted union of
  `config.samples_cohort` + pair IDs (then pair IDs are subtracted);
  any other overlap (including all-pair runtime sheets) fails closed; a
  non-overlapping runtime override is the authoritative bulk set; an sc_group
  equal to a pair ID fails closed. An empty `pairs_list = ""` default in
  `[config]` keeps that fallback template resolvable when no `[[pairs]]`
  entries are declared (the engine-derived value overrides it whenever pairs
  exist; it is also exported verbatim by `config_export`).
`test/test_scripts.py` and `test/test_script_linking.py` assert static
disjointness, guard source, and a command-aware fail-closed sweep for shell
script invocations: exact per-interpreter option tables (Python `-c`/`-m`;
shell clustered flags/`-c`/`-s`; Perl `-e`/`-E` vs `-M`/`-I`/`-K`/`-d`;
Ruby `-e` vs `-E`/`-K`/`-I`; Node `-e`/`-p`/`--eval`/`--print` vs
`-r`/`-C`; PHP `-r` vs `-f`/`--file`; Rscript `-e`/`--expr` vs `--file`;
awk/gawk `-f`/`--file` including attached `-fFILE`/`--file=FILE`; Lua/Julia
`-e`), wrapper prefixes (`/usr/bin/env`, `env -S` re-splitting, `timeout`
`-s`/`-k`/`--signal`/`--kill-after`/duration, `sudo` `--user`/`-u`/`-g`/
etc., `nice -n`, `nohup`, `stdbuf`, `ionice`, `command`, `exec`, `time`,
`builtin`, `xargs`), recursive shell `-c`/`eval`, and stdin
heredoc/here-string/redirection/pipe detection for interpreters without a
script argument. Interpreter positional script arguments and direct
executable script paths must be fully literal declared inputs, with fully
literal tracked scripts-directory concatenations resolving
(`SDIR=scripts; python3 "$SDIR/helper.py"`, `"$SDIR/helper".py`,
`"${SDIR}helper.py"`); dynamic `$()`/backtick/`${VAR}` tails, quoted/adjacent
splices, partial/globbed extensions (`helper.p?`, `helper.[p]y`, `helper.*`,
`scripts/*`), variable-carried filenames (`H=helper.py; scripts/$H`),
variable-carried prefixes plus appended extensions (`P=scripts/helper;
python3 $P.py`), nested/combined forms and transitive script chains are
unresolved dynamic. Non-script options and data globs (`--outdir $OUT`,
`--threads $T`, `data/*.bam`, `$(date).log`), fully literal non-script paths
(`scripts/README.md`), safe inline evaluation (`python3 -c`, `bash -c`,
`Rscript -e`, `perl -ne`, `node -p`, `php -r`, `awk` inline) and clearly
non-script expansions outside `scripts/` are ignored;
`test/run_rules.py` renders and executes extra
`[[sample_groups]]` entries, pair/bulk overlaps, and runtime sample-list
overrides with mutations; `test/engine_workdir_checks.py` runs the real
engine test workflow with fresh external `--workdir`s and runtime `--samples`
forms (`+@sheet`, `@sheet`, comma lists, filters, `ready`, malformed/plain
paths), verifying source linking, sentinel preservation, normal overrides,
and mutation detection.

## Source

Upstream: **[epigen/genome_tracks](https://github.com/epigen/genome_tracks)**
@ `v2.0.5` (commit `e7016b746d98be1e824ed6a3b767574458ce7cf7`), MIT license.
Created 2026-08-15; this workflow may lag behind upstream releases. See
[NOTICE.md](NOTICE.md) for attribution.

## Fidelity

| Upstream rule | oxo-flow rule | Tool (version) | Notes |
|---|---|---|---|
| — (port guard) | `validate_bulk_samples` | python3 (stdlib) + shell | new per-bulk-sample safety rule (not upstream): expands over every selected bulk sample (including runtime `--samples` sheet groups), rejects samples equal to a configured pair ID or colliding with an emitted/declared sc group before any guarded rule runs, and writes `results/genome_tracks/guard/{sample}.ok`; declared dependency of `merge_bams`, `coverage`, `merge_sc_bams`, `coverage_sc`; `main.oxoflow` + `scripts/export_config.py` declared inputs so external `--workdir` targeted runs link them |
| `merge_bams` | `merge_bams` | samtools 1.19.2 | identical command (`samtools merge -@ N` + `samtools index -@ N -b`); the per-group BAM list comes from `{config.bam_dir}/{group}/*.bam` glob instead of the annotation CSV's `bam` column (which is still copied verbatim by `annot_export`); `main.oxoflow` and `scripts/export_config.py` are declared inputs and filtered out of the BAM list so external `--workdir` runs link the guard helper; fails closed before stale clearing when the runtime `{sample}` is a configured pair ID or collides with any emitted/declared sc group (`export_config.py --sc-group-names`; sc-group check skipped when `sc_enabled=false`), after `validate_bulk_samples` dependency; `threads: 4 × config.threads` baked in as `threads = 4` |
| `coverage` | `coverage` | deepTools 3.5.5 | same `bamCoverage` command and `> {bw}.log 2>&1` redirect; `--binSize 10 --normalizeUsing RPGC --effectiveGenomeSize 2407883318` default, but the rule appends `-p {threads}` (4) instead of upstream's `-p max` so processes stay within the 4-CPU allocation (a `-p` in `bamCoverage_parameters` is overridden by the trailing flag); strict shell (`set -euo pipefail`), rule-scoped stale bigWig/log removal, nonzero on tool failure and non-empty bigWig validation; `main.oxoflow` + `scripts/export_config.py` declared inputs and `validate_bulk_samples` dependency, fail-closed pair-ID bullet + sc-group collision guard before stale clearing (`--sc-group-names`, sc check skipped when `sc_enabled=false`) |
| Snakefile load-time gene annotation (`parse_gene`/`parse_region`, `gene_annot_df`) | `annotate_genes` | python3 (stdlib) | new single-instance rule; same algorithm (BED scan, min start / max end across isoforms on ONE chromosome, `base_buffer` extension clamped at genomic start 0, no buffer for `chr:start-end` regions, `genes_not_found.csv`, `:`→`-` name replacement); a requested gene name that occurs on multiple chromosomes is rejected as ambiguous instead of merging loci across chromosomes; upstream computes it in the Snakemake base env (numpy/pandas) — the port script uses only stdlib, so the upstream `global.yaml` env is not needed. Accepts plain or gzipped BED (magic-byte detection), skips `#`/`track`/`browser` headers and blank lines, fails clearly on malformed/short lines and negative `base_buffer` |
| `plot_tracks` | `plot_tracks` | gtracks 1.12.6, pyGenomeTracks 3.8 | identical `gtracks` invocation (coordinates, `--genes`, optional `--max ymax`, `--gene-rows`/`--genes-height` = isoform count, `--x-axis`, `--width`, `--color-palette` with `#000000` default; colors passed as separate argv items, sorted groups); per-gene/region fan-out uses `[[pairs]]` `pair_id`; bigWig inputs come from `config.samples_cohort` + `config.sc_groups` (never derived `config.samples_list`, which also contains pair IDs); strict shell with stale-output clearing, missing-bigWig/annotation guards and non-empty output check; `depends_on = ["coverage"]` retained for engine 0.12 compatibility; executed with a gtracks stub in `test/run_rules.py` |
| `ucsc_hub` | `ucsc_hub` | python3 (stdlib) | identical hub content (hub.txt, genomes.txt, trackDb.txt with hex→RGB colors, `../{group}.bw` relative symlinks) ported from the Python run block to `scripts/ucsc_hub.py`; groups = `config.samples_cohort` + `config.sc_groups`; stale symlinks for removed/missing groups are cleared on reruns; the per-group symlinks are side effects (outputs declared only for the three text files) |
| `env_export` | `env_export_pygenometracks` / `env_export_sinto` / `env_export_igv_reports` | conda | upstream fans `{env}` over the three envs; oxo-flow cannot wildcard `[rules.environment]`, so one rule per env — identical `conda env export` shell, each rule exports its own activated env (the engine's `conda run -n <env>` wrapper + `conda env export` = the upstream semantics, verified live with conda 26.1.1). Upstream runs it in `rule all`; the port gates it on `env_export_enabled` (default off) so the default graph is unchanged — the checked-in `envs/*.yaml` serve the same reproducibility role. Shell hardened with strict mode/stale clearing/non-empty `name:` validation and executed with a conda stub in `test/run_rules.py`; DRAFT (the three real env builds not yet run) |
| `config_export` | `config_export` | python3 (stdlib, 3.8+) | `json.dump(config)` equivalent: `scripts/export_config.py` dumps the workflow's `[config]` table; `main.oxoflow` and `scripts/export_config.py` are declared inputs (external `--workdir` links the script); uses stdlib `tomllib` on Python 3.11+ and an embedded stdlib-only TOML 1.0-subset reader on older system pythons (no conda env needed) that fails closed on invalid TOML with line/column errors and preserves lone-CR/CRLF parity (`newline=""`); also provides `--bulk-samples`, `--runtime-bulk-samples` and `--sc-group-names` for the explicit/runtime bulk-sc collision guards (fail-closed on pair/bulk overlap, runtime ambiguity, duplicate identifiers, non-enumerable discovery); covered by differential parity/invalid matrices against `tomllib`, a real pre-3.11 interpreter run where available, simulated-Python<3.11 runs, mutation checks, and static script-linking sweeps |
| `annot_export` | `annot_export` | cp | identical (`cp` of the annotation CSV) |
| `gene_list_export` | `gene_list_export` | cp | identical (`cp` of the gene list CSV) |
| `split_sc_bam` | `split_sc_bam_sinto` + `split_sc_bam` | sinto 0.10.0 | the original single-stage rule was live-verified 2026-08-23 (tx-ubuntu, exit 0 — see the site audit): same `sinto filterbarcodes -b -c --outdir -p` command + upstream's touch-empty-bam fallback for groups absent in a sample (replaced by a header-only-BAM fallback for modern samtools). Concurrency fix (validate/lint/dry-run/debug verified on oxo-flow 0.35.1/0.36.1 and executed with sinto/samtools stubs in `test/run_rules.py`; pending live run with real sinto): upstream runs sinto once per sample and emits all group BAMs in one pass, so the port now splits the work in two stages — `split_sc_bam_sinto` (one instance per `sc_sample`) stages the input BAM under `sc_sinto/<sc_sample>/_stage/`, indexes it once, runs sinto once into `sc_sinto/<sc_sample>/`, and writes header-only BAMs for absent groups; `split_sc_bam` (one instance per `sc_sample` × `sc_group`) publishes the declared `sc_bams/<sc_sample>/<sc_group>.bam` from the read-only staging dir (copy/hardlink + `samtools quickcheck`). Fan-out still uses `[[values]]` `sc_sample` × `sc_group` (upstream derives them from metadata TSVs at load time; keep `[[values]] sc_sample`/`sc_group` in sync with `sc_bam_dir`/`sc_metadata`/`sc_groups`); upstream's `{sample}` = BAM-path md5 is replaced by readable sc ids |
| `merge_bams` (sc variant) | `merge_sc_bams` | samtools 1.19.2 | fail-closed guard (`validate_bulk_samples` dependency + shell pair-ID check) reconciles declared/runtime bulk samples via `export_config.py --runtime-bulk-samples` (`main.oxoflow` + script declared inputs) and rejects an sc group colliding with any bulk sample, an sc_group equal to a pair ID, pair_id/bulk-sample overlap (including all-pair runtime sheets), duplicate identifiers, undeclared runtime pair IDs, or runtime list ambiguity before touching shared outputs; live-verified 2026-08-23: upstream switches `merge_bams` inputs per wildcard (sc groups read `sc_bams/`, bulk groups the annotation BAM column); oxo-flow cannot switch inputs per wildcard, so the sc variant is a separate rule writing the same `merged_bams/` namespace, gated on `sc_enabled`. BAM inputs are built only from the declared `config.sc_samples` list (kept in sync with `[[values]] sc_sample`) with exact per-sample paths, never a broad `sc_bams/*/` glob, so a removed sample's stale directory is ignored; `main.oxoflow` and `scripts/export_config.py` are declared inputs for the guard helper (not merged); missing declared inputs fail closed |
| `coverage` (sc variant) | `coverage_sc` | deepTools 3.5.5 | live-verified 2026-08-23 (original single-stage sc chain): same hardened `bamCoverage` command (`-p {threads}`, strict shell, stale-output clearing, non-empty output validation) and the same fail-closed bulk/sc collision guards as bulk `coverage` (both bulk and sc sides guard before deletion, with runtime `--samples` reconciliation, `validate_bulk_samples` dependency, and sc_group==pair ID rejection); sc groups' bigWigs join `plot_tracks`/`ucsc_hub` via `config.samples_cohort` + `config.sc_groups` (never derived `config.samples_list`) |
| `make_bed` | `make_bed` | awk | DRAFT: upstream projects `gene_annot_df` to `chr,start,end,name` in Python; the port uses an awk projection of `genes_annotated.tsv` (name,chr,start,end → BED4) with strict shell, stale-output clearing and BED4 shape validation; gated on `igv_report_enabled` like the rule it feeds; output asserted in `test/run_rules.py` |
| `igv_report` | `igv_report` | igv-reports 1.14.1 | DRAFT: **temporarily deactivated upstream** (commented out of `rule all` at v2.0.5), ported as opt-in (`igv_report_enabled = true` + `-t igv_report`); same `create_report --genome --tracks --output` + the upstream `Variants`→`Genes and genomic regions` sed; track list = merged BAMs of `config.samples_cohort` + `config.sc_groups` (never pair IDs), sorted; strict shell clears stale HTML, propagates `create_report` failure, validates non-empty HTML; success/failure/rerun/mutation tested with a create_report stub; memory fixed at the upstream 8000 MB minimum (oxo-flow resources are static) |
| Snakemake `report()` wrappers | — | — | no equivalent in oxo-flow; the report artifacts are written as plain files |

Configuration mapping: upstream `config/config.yaml` keys became `[config]`
keys with upstream defaults, except `result_path` (placeholder path →
`results`), `mem`/`threads` (→ per-rule `[rules.resources]`; upstream's
`4 × threads` for merge/coverage baked in as `threads = 4`), and
`track_colors` (YAML dict → comma-joined `group=#hex` string with the same
`#000000` default). New keys for the ported sc/IGV branches: `sc_enabled`,
`sc_bam_dir`, `sc_metadata` (directory keys — oxo-flow rule inputs cannot
index comma-joined config lists), `sc_groups` (single-cell track groups),
`igv_report_enabled`, `igv_report_memory` (documented mirror; the rule's
`memory` is the fixed upstream minimum), `env_export_enabled` (opt-in, default
off — upstream runs `env_export` in `rule all`; the checked-in `envs/*.yaml`
serve the same reproducibility role, so the port keeps the default graph
unchanged). Group fan-out uses `[[sample_groups]]` (one `{sample}` per
annotation group; `cohort` yields `config.samples_cohort`) + `[[values]]`
`sc_sample` × `sc_group` (`config.sc_groups`), gene/region fan-out uses
`[[pairs]]` only for plot targets. Sample annotation, gene list, genome BED,
metadata TSVs and BAM files must be kept in sync with those tables and
`config.bam_dir`; the annotation CSV itself remains the documentation record
(`annot_export`).

## Test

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
container-directive sweep; plus `test/test_script_linking.py`: command-aware
fail-closed sweep requiring interpreter positional script arguments and
direct executable script command words to be fully literal declared inputs --
including exact option tables (`perl -Mfeature`, `perl -I/path`,
`ruby -Ke`, `ruby -Ilib/e`, `php -dmemory_limit=1G`, `php -fFILE`/`--file`,
`gawk --file=FILE`/`--file`, `bash -e`, `python3 -E`, Node/Rscript/Lua/Julia
options), wrapper variants (`/usr/bin/env`, `env -S`, `timeout -s/-k`,
`sudo --user/-u/-g`, `nice -n`, `stdbuf`, `ionice`, `command`, `exec`,
`xargs`, `nohup`), stdin heredoc/here-string/redirection/pipe fail-closed
errors, tracked-literal resolution (`SDIR=scripts; python3
"$SDIR/helper.py"`, `"$SDIR/helper".py`, `"${SDIR}helper.py"`) versus
dynamic suffixes (`"${SDIR}$(basename helper).py"`), quoted-suffix
substitutions/backticks (`"scripts/$(basename ucsc_hub)".py`,
``"scripts/`echo ucsc_hub`".py``, `"scripts/${NAME}".py`), globbed extensions
(`helper.p?`, `helper.[p]y`, `helper.*`, `scripts/*`), variable-carried
filenames/prefix+extension (`H=helper.py; scripts/$H`, `P=scripts/helper;
python3 $P.py`), nested `$(basename ...)`/quoted splices, recursive
`bash -c`/`sh -c`/`eval` code, and transitive script chains -- while safe
inline `-c`/`-m`/`-e`/`-p`/`-r` execution, non-script options/data globs
(`--outdir $OUT`, `--threads $T`, `data/*.bam`, `$(date).log`), literal
non-script files (`scripts/README.md`) and non-script expansions outside
`scripts/` are allowed; with regression, false-positive, and mutation tests
that disable dynamic detection; and `test/test_export_config_toml.py`:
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

Live status (see the [site audit](https://oxo-flow-community.github.io/about/audits/genome-tracks-2026-08/)): the original single-stage
single-cell chain (`split_sc_bam` → `merge_sc_bams` → `coverage_sc`) was
live-run on 2026-08-23 on tx-ubuntu — the sinto env built, `coverage_sc`
exit 0 with the fixture BAMs (fixtures already on disk; sinto needs a `CB`
tag per read — the generated BAMs have it), and the run's fixes (index
fixture BAMs, `setuptools` + `samtools` pins in the sinto env (now exact:
setuptools 80.9.0 / samtools 1.18 with python 3.10.8, the linux-64 solvable
combination),
header-only-BAM fallback, `plot_enabled` gate) landed in main via PR #2.
The two-stage split (`split_sc_bam_sinto` → `split_sc_bam`, fixing
the concurrent-sinto/index race) is validate/lint/dry-run/debug verified
on oxo-flow 0.35.1/0.36.1 and executed with deterministic sinto/samtools
stubs (2026-12-19) but has **not** been live-run with real sinto yet. The
remaining DRAFT items are the IGV report (`envs/igv_reports.yaml` not built
yet), real `gtracks` plotting, and the env_export real-env builds (mechanics
live-verified with conda 26.1.1). The opt-in plot_tracks, make_bed,
igv_report and env_export_* shells are executed and mutation-tested against
stubs/fixtures in `test/run_rules.py`; that is not a substitute for a live
tool run. The 2026-12-21/22 audit surface changes (portable `config_export`
TOML fallback, `-p {threads}` bamCoverage, explicit/runtime reconciled
bulk-sc collision guards on both bulk and sc rules, declared script inputs
for external `--workdir` source linking, `pairs_list` template default) are
validate/lint/dry-run, stub-mutation and real-engine sandbox verified here
but also predate a fresh live bench run. Minimal remaining live scope: on a Linux box with conda, live-run
the refactored sc chain (`oxo-flow run main.oxoflow -t coverage_sc`) to
confirm the two-stage split produces the same group BAMs; `conda env create
-f envs/igv_reports.yaml` and `oxo-flow run main.oxoflow -t igv_report
igv_report_enabled=true` (verify the `Variants`→`Genes and genomic regions`
label swap in the HTML); run `plot_enabled=true` with real gtracks; and
`oxo-flow run main.oxoflow -t env_export_pygenometracks
env_export_enabled=true` (verify the resolved YAML lands in
`results/genome_tracks/envs/`).

## License

Apache-2.0 for the workflow (see [LICENSE](LICENSE)). Copyright (c) 2026
oxo-flow-community. The upstream workflow is MIT licensed; attribution and
the upstream license text are in [NOTICE.md](NOTICE.md) and
[LICENSE.upstream](LICENSE.upstream).
