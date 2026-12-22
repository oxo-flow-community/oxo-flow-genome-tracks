# oxo-flow-genome-tracks — Genome browser tracks: coverage, gene plots and UCSC hub

<!-- oxo-flow-badges:start -->
[![oxo-flow](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/oxo-flow-community/oxo-flow-community.github.io/status/badges/oxo-flow-genome-tracks-rating.json&cacheSeconds=300)](https://oxo-flow-community.github.io/status/)
[![live](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/oxo-flow-community/oxo-flow-community.github.io/status/badges/oxo-flow-genome-tracks-live.json&cacheSeconds=300)](https://oxo-flow-community.github.io/status/)
[![upstream](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/oxo-flow-community/oxo-flow-community.github.io/status/badges/oxo-flow-genome-tracks-upstream.json&cacheSeconds=300)](https://oxo-flow-community.github.io/status/)
<!-- oxo-flow-badges:end -->

> ⇄ Port of [`epigen/genome_tracks`](https://github.com/epigen/genome_tracks) @ `v2.0.5` — same tools and pinned versions; see [Fidelity](#fidelity) for the documented differences. Part of the [oxo-flow-community catalog](https://oxo-flow-community.github.io/).

[![CI](https://github.com/oxo-flow-community/oxo-flow-genome-tracks/actions/workflows/ci.yml/badge.svg)](https://github.com/oxo-flow-community/oxo-flow-genome-tracks/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)

Generate genome browser tracks from aligned BAM files (RNA-seq, ATAC-seq or
any aligned/mapped data). BAM files are merged per experimental group with
`samtools merge` and indexed; per-group coverage is computed with deepTools
`bamCoverage` into bigWig files (RPGC-normalized by default); an optional
gene/region track-plot step uses `gtracks`/pyGenomeTracks; and a UCSC genome
browser track hub is generated so all tracks can be shared online.

**What you get by default.** With the shipped configuration (and the bundled
single-cell fixture data) the default graph produces merged/indexed BAMs per
bulk and single-cell group (`merged_bams/`), coverage bigWigs (`bigWigs/`),
the UCSC hub (`bigWigs/hub.txt`), annotated genes (`genes_annotated.tsv`;
`genes_not_found.csv` is written only when requested gene symbols are missing
from `genome_bed`), and provenance exports (`configs/`). Three additional
features are **opt-in and off by default**:

- **Genome track plots** (`plot_enabled = true`, `plot_tracks`): per-gene /
  per-region gtracks plots under `tracks/`. They are not part of the default
  output; run `oxo-flow run main.oxoflow -t plot_tracks plot_enabled=true`.
- **IGV report** (`igv_report_enabled = true`, `make_bed` + `igv_report`):
  self-contained `igv-report.html` of all merged BAMs. Deactivated upstream at
  v2.0.5; opt-in here. The `envs/igv_reports.yaml` environment has not been
  built with real igv-reports here (shell tested with a create_report stub).
- **Conda env export** (`env_export_enabled = true`, `env_export_*`): exports
  the resolved environments to `results/genome_tracks/envs/*.yaml`;
  documentation-only (the checked-in `envs/*.yaml` document the pins).

**Single-cell mode** (`sc_enabled`, default `true` in the shipped config, so
without single-cell data set `sc_enabled=false`, clear `sc_groups=` and
`sc_samples=`, and keep the `[[values]]` blocks — see the checklist below):
declare sc samples via a CB-tagged BAM + 2-column barcode TSV (`sc_bam_dir` /
`sc_metadata`), and declare matching `sc_samples` / `sc_groups` /
`[[values]]`. sinto `filterbarcodes` splits each sc BAM once per sample
(`split_sc_bam_sinto`, staged under `sc_sinto/<sc_sample>/`), then
`split_sc_bam` publishes the per-group BAMs under
`sc_bams/<sc_sample>/<sc_group>.bam`; those join the same merge, coverage,
plots and hub as bulk groups.

## Installation

### 1. Install oxo-flow

Requires **oxo-flow >= 0.36.1** (tested with, and CI pinned to, v0.36.1).
Release binary (recommended, checksum-verified):

```bash
curl -fL -o oxo-flow.tar.gz \
  https://github.com/Traitome/oxo-flow/releases/download/v0.36.1/oxo-flow-v0.36.1-x86_64-unknown-linux-gnu.tar.gz
echo "bd5bd067a211aea105c5c8ddb33ab4e17fa243f7a1b9669b13aed504775b158f  oxo-flow.tar.gz" | sha256sum -c -
tar xzf oxo-flow.tar.gz
sudo mv oxo-flow /usr/local/bin/
oxo-flow --version   # expect 0.36.1
```

Alternatively via conda: `conda install -c bioconda oxo-flow-cli` (note: the
conda package may lag behind releases; verify the version; other platform
binaries are on the [releases page](https://github.com/Traitome/oxo-flow/releases)).

### 2. Get this workflow

```bash
git clone https://github.com/oxo-flow-community/oxo-flow-genome-tracks.git
cd oxo-flow-genome-tracks
```

Run commands from the repository root: `result_path`, `bam_dir`, fixture paths
and `results/` are relative to the working directory by default.

### 3. Requirements

**Reference data and inputs (you provide):**

- **BAM files per bulk group** at `<bam_dir>/<group>/*.bam`
  (`test/fixtures/bams/untreated/*.bam`, `.../treated/*.bam`). Input BAMs need
  no index — `merge_bams` produces merged, indexed BAMs (`samtools merge` +
  `samtools index`).
- **Sample annotation CSV** (`sample_annotation`, default
  `test/fixtures/annotation.csv`, columns `bam,group`). It is copied by
  `annot_export` as a documentation record; **it does not drive the fan-out**
  and its `bam` column is not read. Bulk groups are declared in
  `[[sample_groups]]` in `main.oxoflow` and must match the `<bam_dir>/<group>/`
  folder names (update the annotation CSV to match if you want the exported
  copy to reflect your run).
- **Gene list CSV** (`gene_list`, default `test/fixtures/genes.csv`) with
  columns `gene_region,ymax`: one gene symbol or `chr:start-end` region per
  row; `ymax` sets the optional `--max` axis cap (use `0` for no cap). Any
  contig name without `:` or whitespace works (`chrM:1-100`, `chrUn_*`,
  alternate/random contigs), not just `chr[1-9XY]`.
  `annotate_genes` writes each resolved target's name with `:` replaced by
  `-` (e.g. `chr1:1000-2000` becomes `chr1-1000-2000`); for plotting, every
  `[[pairs]]` `pair_id` must equal that annotation name (for a gene, the gene
  symbol; for a region, the `chr:start-end` string with `:` replaced by `-`).
  Region entries are taken verbatim and are never looked up in `genome_bed`;
  a region pair ID therefore need not appear literally in `gene_list` or the
  BED.
- **Genome BED for gene annotation** (`genome_bed`, default
  `test/fixtures/genome_bed/ref.bed.gz`): plain or gzipped UCSC BED; 12-column
  layout expected, `#`/`track`/`browser` headers and blank lines skipped,
  malformed records fail with a clear nonzero error. No genome FASTA or GTF is
  required; `bamCoverage` uses the built-in `--effectiveGenomeSize` value in
  `bamCoverage_parameters` (default mm10, `2407883318` bp).
- **Single-cell data (optional, on by default in the shipped config)**:
  one aligned BAM per sc sample at `<sc_bam_dir>/<sc_id>.bam` with a `CB`
  cell-barcode tag per read, plus one 2-column barcode TSV (`barcode<TAB>group`,
  no header) per sample at `<sc_metadata>/<sc_id>.tsv`. Unique group values of
  column 2 must be listed in `config.sc_groups` and `[[values]] sc_group`;
  sample ids must match `config.sc_samples` and `[[values]] sc_sample`. When
  you have no single-cell data, set `sc_enabled = false`, clear
  `sc_groups = ""` (and optionally `sc_samples = ""`), and **keep** the
  `[[values]]` `sc_sample`/`sc_group` blocks: the sc rules are gated off, but
  validation needs those declarations as wildcard sources (removing them
  fails with E003). With `sc_groups` cleared, validate/dry-run log one benign
  `WARN expand_inputs pattern contributed zero inputs` line per track
  consumer (`plot_tracks_*`, `ucsc_hub`, `igv_report`) — exit status and the
  plan are unaffected; the warnings disappear once sc groups are configured.
  Single-cell group names must be disjoint from bulk group names
  (`merged_bams/` and `bigWigs/` are shared namespaces); the guards fail
  closed on collisions before touching shared outputs.

**Compute:** `merge_bams`/`coverage` (samtools/bamCoverage) and the sc
`split_sc_bam_sinto`/`merge_sc_bams`/`coverage_sc` rules use 4 CPUs / 4000 MB;
`annotate_genes`, `plot_tracks` and the `env_export_*` rules use 1 CPU /
4000 MB; the remaining helper rules (`validate_bulk_samples`, `ucsc_hub`,
`annot_export`, `gene_list_export`, `config_export`, `split_sc_bam`,
`make_bed`) use 1 CPU / 1000 MB; `igv_report` is fixed at the upstream
8000 MB minimum. Per-rule values live in each `[rules.resources]` block.
`[defaults] time_limit = "24h"` gives long deepTools/igv-reports runs headroom
(fixture-scale rules finish in seconds).

**Tools:** conda environments with pinned dependencies, declared per
rule in `main.oxoflow` — `envs/pygenometracks.yaml` (samtools 1.19.2,
deepTools 3.5.5, pyGenomeTracks 3.8, python 3.10.13, seaborn 0.12.2,
pybedtools 0.10.0, gff2bed 1.0.3, pytest 8.3.5, pip 24.0; gtracks 1.12.6 via
pip `--require-hashes` with a wheel/sdist hash lock in
`envs/pygenometracks-pip-lock.txt`), `envs/sinto.yaml` (sinto 0.10.0,
samtools 1.18, python 3.10.8, setuptools 80.9.0) and
`envs/igv_reports.yaml` (igv-reports 1.14.1, python 3.8.19, pysam 0.22.0,
opt-in only). Conda/mamba builds them on first run. Helper rules
(`annotate_genes`, `ucsc_hub`, `config_export`, `validate_bulk_samples`) need
only a system `python3` (3.8+); `config_export` uses stdlib `tomllib` on
Python 3.11+ and falls back to an embedded stdlib-only TOML reader on older
pythons, failing closed on invalid TOML. Exact pins and hashes live in
`envs/*.yaml` and `envs/*-pip-lock.txt`; the rule-by-rule mapping is in
[docs/fidelity.md](docs/fidelity.md).

**Disk:** results land under `results/genome_tracks/`; merged BAMs plus
per-group bigWigs dominate, plus small `guard/{sample}.ok` markers.

## Usage

### Shipped fixture quickstart

```bash
oxo-flow validate main.oxoflow
oxo-flow dry-run main.oxoflow
oxo-flow run main.oxoflow -j 8
# run a subset (one bulk sample)
oxo-flow run main.oxoflow --samples first:1
# opt-in track plots
oxo-flow run main.oxoflow -t plot_tracks plot_enabled=true
# opt-in IGV report (DRAFT env) and env exports
oxo-flow run main.oxoflow -t igv_report igv_report_enabled=true
oxo-flow run main.oxoflow -t env_export_pygenometracks env_export_enabled=true
```

### Running on your own data

1. Put BAM files at `<bam_dir>/<group>/*.bam` for each bulk group.
2. Edit `main.oxoflow`:
   - `[config]`: set `bam_dir`, `project_name`, `result_path` (default
     `results`), `genome_bed`, `gene_list`, `genome` and `bamCoverage_parameters`
     (`--effectiveGenomeSize` for your genome), `email` (hub contact),
     `track_colors`, and other keys from the table below.
   - `[[sample_groups]]` `samples`: **this is the bulk group fan-out** — set it
     to your group folder names:

     ```toml
     [[sample_groups]]
     name = "cohort"
     samples = ["groupA", "groupB"]
     ```

     Bulk `{sample}` rules (`validate_bulk_samples`, `merge_bams`, `coverage`)
     expand over **every** `[[sample_groups]]` entry, not only `cohort`;
     `ucsc_hub`, `plot_tracks` and `igv_report` expand only over the `cohort`
     entry (`config.samples_cohort`) plus `config.sc_groups`. Put every group
     you want in the hub/plots in `cohort`; extra `[[sample_groups]]` entries
     get merged BAMs and coverage bigWigs only. `config.samples_cohort` is
     derived from the `cohort` entry; do not set or override `samples_cohort`
     itself (edit the `cohort` entry instead; see below).
   - If you have no single-cell data, set `sc_enabled = false` and clear
     `sc_groups = ""` (optionally clear `sc_samples = ""`), but **leave the
     `[[values]]` `sc_sample`/`sc_group` blocks in place**: the sc rules are
     gated off by `sc_enabled = false`, yet validation needs those declarations
     as wildcard sources for their outputs (removing them fails with E003).
     The cleared `sc_groups` expand patterns log a benign
     `WARN expand_inputs pattern contributed zero inputs` line per track
     consumer during validate/dry-run (exit status and plan unaffected).
     Otherwise update `[[values]] sc_sample`/`sc_group`, `config.sc_samples`,
     `config.sc_groups`, `sc_bam_dir` and `sc_metadata`.
   - `[[pairs]]` `pair_id` selects the gene/region plotted when
     `plot_enabled = true`. It must equal the annotation name generated from
     `gene_list`: for a gene symbol, that symbol; for a region, the
     `chr:start-end` entry with `:` replaced by `-` (`gene_list` row
     `chr1:1000-2000` → `pair_id = "chr1-1000-2000"`). Region pair IDs are
     taken verbatim from the coordinates (no BED lookup) and are never
     bigWig/BAM inputs. Keep pair IDs distinct from bulk/sc group names.
3. Update `sample_annotation` if you want the exported annotation copy to
   match your groups (not required for the run).
4. Validate, preview and run:

   ```bash
   oxo-flow validate main.oxoflow
   oxo-flow dry-run main.oxoflow
   oxo-flow run main.oxoflow -j 8
   ```

Runtime `--samples` sheets/filters are authoritative (`+@sheet.tsv` append,
`@sheet.tsv` replace, comma lists, explicit names, `first:N`, `ready`); a
runtime bulk sample colliding with a single-cell group, or a pair/sample
ambiguity, fails closed before shared outputs are touched. See
[docs/runtime-samples.md](docs/runtime-samples.md) for the full guard rules.

## Configuration

All settings live in the `[config]` table of `main.oxoflow` and can be
overridden on the command line as `key=value` (or `--arg key=value`).

| Key | Default | Unit / meaning |
|---|---|---|
| `project_name` | `myData` | Label used in exported config/annotation names and the UCSC hub `shortLabel`/`longLabel`. |
| `result_path` | `results` | Output root; results land under `{result_path}/genome_tracks/`. |
| `sample_annotation` | `test/fixtures/annotation.csv` | Annotation CSV (`bam,group`); copied by `annot_export` as documentation only — does not drive fan-out. |
| `bam_dir` | `test/fixtures/bams` | BAM root; expects one subdirectory per group (`<bam_dir>/<group>/*.bam`). |
| `email` | `your.email@example.com` | Contact email written to the UCSC hub `hub.txt`; replace with your address (upstream default was an author address). |
| `genome` | `mm10` | UCSC genome assembly label used in the hub (`bigWigs/{genome}/trackDb.txt`). |
| `bamCoverage_parameters` | `--binSize 10 --normalizeUsing RPGC --effectiveGenomeSize 2407883318` | deepTools `bamCoverage` options; bin size in bp, `effectiveGenomeSize` in bp (mm10 default; change for other genomes). The rules append `-p {threads}` (4 CPUs), overriding any `-p` here/upstream `-p max`. |
| `gene_list` | `test/fixtures/genes.csv` | CSV with `gene_region,ymax`; `gene_region` is a gene symbol or `chr:start-end`; `ymax=0` means no `--max` cap; annotation names rewrite `:` to `-` (so a region plots with `pair_id` = `chr-start-end`). |
| `genome_bed` | `test/fixtures/genome_bed/ref.bed.gz` | Genome BED for gene annotation (plain or gzip; 12-column UCSC layout). |
| `x_axis` | `bottom` | x-axis placement passed to gtracks (`--x-axis`). |
| `width` | `20` | Plot width passed to gtracks (`--width`). |
| `base_buffer` | `2000` | Extension in bp around gene-symbol targets (clamped at position 0; regions are not extended). |
| `file_type` | `pdf` | Output plot format/extension under `tracks/{pair_id}.{file_type}` (e.g. `pdf`, `png`). |
| `track_colors` | `untreated=#800080,treated=#00FFFF` | Comma-joined `group=#hex`; groups not listed default to `#000000`. |
| `pairs_list` | `""` | Engine-derived pair-ID list (populated from `[[pairs]]`); empty template default. |
| `plot_enabled` | `false` | Enable `plot_tracks` (gene/region gtracks plots); off by default in this port. |
| `sc_enabled` | `true` | Single-cell chain gate; set `false` (clear `sc_groups` and optionally `sc_samples`, but keep the `[[values]]` blocks) without single-cell data. |
| `sc_bam_dir` | `test/fixtures/sc_bams` | Directory of `{sc_id}.bam` single-cell BAMs (each read needs a `CB` tag). |
| `sc_metadata` | `test/fixtures/sc_metadata` | Directory of `{sc_id}.tsv` barcode→group TSVs (2 columns, no header). |
| `sc_groups` | `g1,g2` | Comma-separated single-cell track groups (unique TSV column-2 values); disjoint from bulk group names; clear (`sc_groups = ""`) when `sc_enabled=false` (the empty expand patterns then log a benign `WARN expand_inputs pattern contributed zero inputs` per track consumer; exit 0). |
| `sc_samples` | `sc1,sc2` | Comma-separated sc sample ids; must match `[[values]] sc_sample` (exact input list for `merge_sc_bams`); may be cleared when `sc_enabled=false`. |
| `igv_report_enabled` | `false` | Enable `make_bed` + `igv_report` (opt-in; deactivated upstream). |
| `igv_report_memory` | `"8000M"` | Informational mirror of the rule's fixed 8000 MB (upstream dynamic `max(2 × size, 8000)` not expressible statically). |
| `env_export_enabled` | `false` | Enable the three `env_export_*` conda env snapshot rules (opt-in). |
| `[defaults] time_limit` | `"24h"` | Per-rule wall-time limit; per-rule `[rules.resources]` may override. |

**Group fan-out and guards.** Bulk groups come from `[[sample_groups]]`; sc
samples/groups from `[[values]]` `sc_sample` × `sc_group` (match them in
`sc_samples`/`sc_groups`); plot targets from `[[pairs]]` (each `pair_id` must
equal the annotation name from `gene_list` — a gene symbol, or a region with
`:` replaced by `-` — and pair IDs are never bigWig/BAM inputs). The engine
expands bulk `{sample}` rules over **every** `[[sample_groups]]` entry, while
track consumers (`ucsc_hub`, `plot_tracks`, `igv_report`) expand only over
`config.samples_cohort` (the `cohort` entry) + `config.sc_groups`; extra
`[[sample_groups]]` entries therefore produce `merged_bams/` and `bigWigs/`
only and are omitted from the hub and plots. `config.samples_cohort` is
derived from the `cohort` `[[sample_groups]]` entry by default; **do not set
or override `samples_cohort` in `[config]` or on the command line**. The
engine accepts such an override, but bulk `merge_bams`/`coverage` still fan
out over `[[sample_groups]]`, silently desynchronizing track consumers
(`bigWigs/`/`merged_bams/` names) from the bulk outputs; edit the `cohort`
entry instead. Keep the annotation CSV,
gene list, genome BED, metadata TSVs and BAMs in sync with these tables and
`bam_dir`. The engine's derived `config.samples_list` also contains pair IDs,
so track consumers expand over `config.samples_cohort` and
`config.sc_groups`, never `config.samples_list`. `validate_bulk_samples` checks every selected bulk sample; both bulk and sc sides guard before deletion, with runtime `--samples` reconciliation through
`export_config.py --runtime-bulk-samples` and `--sc-group-names` (details:
[docs/runtime-samples.md](docs/runtime-samples.md);
[defined-input checker](docs/script-linking.md)). When `sc_enabled=false`,
clear `sc_groups=` and keep the `[[values]]` blocks in place (gated off).

## Outputs

Default outputs and opt-in additions (relative to the working directory):

```text
results/genome_tracks/
├── merged_bams/{group}.bam(.bai)      bulk + sc merged, indexed BAMs
├── bigWigs/{group}.bw                 RPGC-normalized coverage bigWigs
├── bigWigs/hub.txt                    UCSC track hub entry point
├── bigWigs/genomes.txt                hub genome list
├── bigWigs/{genome}/trackDb.txt       track definitions
├── bigWigs/{genome}/{group}.bw        relative symlinks to ../{group}.bw
├── sc_sinto/{sc_sample}/              staged per-sample sinto split (input + per-group BAMs)
├── sc_bams/{sc_sample}/{sc_group}.bam published single-cell per-group BAMs
├── genes_annotated.tsv                annotated gene/region coordinates (name, chr, start, end, count, ymax)
├── genes_not_found.csv                CONDITIONAL: requested gene symbols missing from genome_bed (absent when all resolve)
├── guard/{sample}.ok                  validate_bulk_samples marker
├── configs/{project_name}_annot.csv   copy of sample_annotation (documentation)
├── configs/gene_list.csv              copy of gene_list
├── configs/{project_name}_config.yaml JSON dump of static [config] defaults (not CLI overrides)
├── tracks/{pair_id}.{file_type}       OPT-IN plot_tracks output (plot_enabled=true)
├── igv-report.html                    OPT-IN IGV report (igv_report_enabled=true)
└── envs/{pygenometracks,sinto,igv_reports}.yaml  OPT-IN env exports (env_export_enabled=true)
```

To use the UCSC hub, serve `results/genome_tracks/bigWigs/` over HTTP(S) and
open the served `hub.txt` URL in the UCSC Genome Browser (UCSC fetches hub
files over HTTP(S); a local file path alone is not a usable hub URL). Inspect
`genes_annotated.tsv` (and `genes_not_found.csv` when present — it lists only
missing gene symbols, never regions) to confirm gene/region annotation,
`merged_bams/*.bam(.bai)` and `bigWigs/*.bw` for track data, and
`configs/{project_name}_config.yaml` for the declared `[config]` defaults.
That file is a JSON dump of the workflow file's static `[config]` table
(upstream `json.dump(config)` parity); its name uses the effective
`project_name`, but CLI `--arg`/positional overrides are not written into it.
`merged_bams/` and `bigWigs/` are produced for every `[[sample_groups]]`
bulk sample plus `config.sc_groups`; the hub and plots include only
`config.samples_cohort` (the `cohort` entry) + `config.sc_groups`.

## Status and tested scope

| Scope | Status |
|---|---|
| Default bulk path (`merge_bams`, `coverage`, `annotate_genes`, `ucsc_hub`, exports) | Previously exercised end-to-end with real tools on the fixture BAMs; covered by executed stub/fixture tests and real-engine sandbox tests. |
| Single-cell original single-stage chain (`split_sc_bam` → `merge_sc_bams` → `coverage_sc`) | Previously exercised end-to-end with real sinto on fixture BAMs. |
| Current two-stage sc split (`split_sc_bam_sinto` → `split_sc_bam`) | validate/lint/dry-run verified and executed with deterministic sinto/samtools stubs; **not yet run with real sinto**. |
| `plot_tracks` (`plot_enabled=true`) | Executed with a gtracks stub for a region and multi-isoform gene `Tmem26`; **not run with real gtracks**. |
| `igv_report` / `make_bed` (`igv_report_enabled=true`) | DRAFT: `create_report` stub tests; `envs/igv_reports.yaml` not built with real igv-reports here. |
| `env_export_*` (`env_export_enabled=true`) | DRAFT: conda stub shell tests; real env builds not run here. |

The offline test runner (`test/run_rules.py`) executes rendered rule shells
with deterministic stubs/fixtures, not real deepTools/gtracks/igv-reports/
sinto/conda environments. Status history and remaining real-tool scope are in
[docs/verification.md](docs/verification.md).

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `merge_bams` finds no inputs / missing BAMs | Put BAMs in `<bam_dir>/<group>/*.bam`; `[[sample_groups]]` `samples` must equal the group folder names in `bam_dir`. |
| Adding rows/groups to `annotation.csv` does nothing | Expected: the annotation CSV is documentation only. Edit `[[sample_groups]]` (bulk), `[[values]]` (sc) and `[[pairs]]` (plots) in `main.oxoflow`. `config.samples_cohort` is derived from the `cohort` `[[sample_groups]]` entry by default: **do not set or override `samples_cohort` in `[config]` or on the command line** — the engine accepts it, but bulk `merge_bams`/`coverage` still fan out over `[[sample_groups]]`, silently desynchronizing track consumers (`ucsc_hub`/`plot_tracks`/`igv_report`) from bulk outputs. Edit the `cohort` entry instead, and keep `[[sample_groups]]`, `[[values]]` and `sc_groups` in sync. |
| `plot_tracks` / `tracks/*.pdf` missing | `plot_enabled` is `false` by default in this port. Run with `plot_enabled=true` (and `-t plot_tracks`). Each `[[pairs]]` `pair_id` must equal the annotation name from `gene_list`: a gene symbol present in `genome_bed`, or a region `chr:start-end` with `:` replaced by `-` (e.g. `chr1-1000-2000` for `chr1:1000-2000`); region IDs are not looked up in the BED and need not appear literally in `gene_list`. |
| Single-cell rules run or fail when you have no sc data | Set `sc_enabled = false` and `sc_groups = ""` (optionally `sc_samples = ""`); **leave the `[[values]]` `sc_sample`/`sc_group` blocks in place** — the rules are gated off, but validation needs those declarations as wildcard sources (removing them fails with E003). |
| `single-cell group collides` / pair ID ambiguity errors | Bulk and single-cell group names must be disjoint, and pair IDs must not equal group names. The guards fail closed before touching shared outputs; rename the group/pair. |
| `genes_not_found.csv` lists a gene, or annotation is ambiguous | `genes_not_found.csv` is written only when requested gene symbols are absent from `genome_bed`; region entries are never listed there and are not checked against the BED (ensure region coordinates/contig names are compatible with the coverage bigWigs and hub `genome`). Gene names must occur on a single chromosome in `genome_bed`. |
| Wrong coverage scale or genome label in hub | Update both `genome` and `bamCoverage_parameters` `--effectiveGenomeSize` for your assembly (default is mm10). |
| bamCoverage uses unexpected threads | The rule appends `-p {threads}` (4), overriding any `-p` in `bamCoverage_parameters` or upstream `-p max`; edit rule resources if you need a different count. |
| IGV report / env exports fail | Both are opt-in DRAFT branches; the IGV env is not built by default and `env_export_*` requires conda plus built environments. See [docs/verification.md](docs/verification.md). |
| Runtime `--samples` sheet causes a fail-closed error | Bulk sample IDs, sc groups and pair IDs collide or a sheet adds pair IDs as bulk samples; see [docs/runtime-samples.md](docs/runtime-samples.md). |

## Source

Upstream: **[epigen/genome_tracks](https://github.com/epigen/genome_tracks)**
@ `v2.0.5` (commit `e7016b746d98be1e824ed6a3b767574458ce7cf7`), MIT license.
Created 2026-08-15; this workflow may lag behind upstream releases. See
[NOTICE.md](NOTICE.md) for attribution.

## Fidelity

This port preserves upstream tools and pinned versions with documented
differences: the per-group BAM list comes from a `{bam_dir}/{group}/*.bam` glob
instead of the annotation CSV `bam` column (which is still copied for
documentation); `bamCoverage` gets `-p {threads}` instead of `-p max`;
`plot_tracks` is opt-in here (`plot_enabled=false`); `env_export` and the IGV
report are opt-in/off by default; and per-bulk-sample/collision guards were
added. The full rule-by-rule fidelity table and configuration mapping are in
[docs/fidelity.md](docs/fidelity.md); exact package pins and the pip hash lock
are in `envs/*.yaml` and `envs/*-pip-lock.txt` (summary in Tools above).

## Test

```bash
bash test/run.sh                     # validate/lint/dry-runs + unit/static/shell tests
OXO=/path/to/oxo-flow bash test/run.sh
python3 test/run_rules.py            # executed rule shells with deterministic stubs
python3 test/engine_workdir_checks.py  # real-engine external --workdir checks
```

The `test/` suite itself requires **Python 3.11+** (it uses stdlib `tomllib`
as its TOML reference; on older interpreters both test files exit with a
clear message). The workflow helpers themselves support Python 3.8+ —
`config_export` embeds a fallback TOML reader, and
`test/test_export_config_toml.py` additionally executes it under a real
pre-3.11 interpreter when one is available.

`test/run.sh` runs `validate`/`lint`/dry-run/debug checks (including the
single-cell path, opt-in `plot_tracks`/IGV/`env_export_*` plans, and
config-export TOML parity/fallback checks with `tomllib`), unit/static tests
(`test/test_scripts.py`, `test/test_script_linking.py`,
`test/test_export_config_toml.py`) and env/pip-lock audits.
`test/run_rules.py` executes the rendered shells in a scratch directory with
stub tools and mutation checks; `test/engine_workdir_checks.py` runs the real
engine with external `--workdir`s and runtime `--samples` forms. CI runs the
same suite on the pinned oxo-flow v0.36.1 release asset. Detailed coverage
and honest limits are in [docs/testing.md](docs/testing.md) and
[docs/script-linking.md](docs/script-linking.md).

## License

Apache-2.0 for the workflow (see [LICENSE](LICENSE)). Copyright (c) 2026
oxo-flow-community. The upstream workflow is MIT licensed; attribution and
the upstream license text are in [NOTICE.md](NOTICE.md) and
[LICENSE.upstream](LICENSE.upstream).
