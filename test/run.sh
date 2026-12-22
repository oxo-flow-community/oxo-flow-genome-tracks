#!/usr/bin/env bash
# Acceptance test for oxo-flow-genome-tracks port (epigen/genome_tracks v2.0.5).
# Usage: ./test/run.sh            (uses ./main.oxoflow)
set -euo pipefail
cd "$(dirname "$0")/.."
OXO=${OXO:-oxo-flow}
TMPOXO=$(mktemp -d "${TMPDIR:-/tmp}/oxo-genome-tracks.XXXXXX")
trap 'rm -rf "$TMPOXO"' EXIT

# Print one rule instance's block from an `oxo-flow debug` dump.
rule_block() {
  awk -v needle="Rule: $1 " '
    /^── Rule: / { inblock = (index($0, needle) > 0); next }
    inblock
  ' "$2"
}

# Stage a complete own-data workflow directory. oxo-flow >= 0.38 resolves
# declared env/script/fixture inputs relative to the workflow file directory,
# so temp workflow copies need envs/, scripts/, test/ and main.oxoflow beside
# the workflow file (like a real clone).
stage_workdir() {
  local dir=$1
  mkdir -p "$dir"
  ln -s "$PWD/scripts" "$dir/scripts"
  ln -s "$PWD/test" "$dir/test"
  ln -s "$PWD/envs" "$dir/envs"
}

# The suite asserts `[run` plan states, but oxo-flow's freshness gate skips a
# rule when its complete output set already exists on disk. results/ is
# gitignored, so leftovers from a previous live run silently flip those
# assertions on re-runs (CI-fresh clones are unaffected) — start every suite
# from a clean slate.
rm -rf results .oxo-flow logs

echo "==> validate"
"$OXO" validate main.oxoflow

echo "==> lint (warnings are acceptable, errors are not)"
"$OXO" lint main.oxoflow

echo "==> metadata.json rule_count/scope match the workflow rules"
python3 - <<'PY'
import json
import re
import sys

with open("metadata.json") as fh:
    meta = json.load(fh)
text = open("main.oxoflow").read()
rule_names = []
in_rules = False
for line in text.splitlines():
    stripped = line.strip()
    if stripped == "[[rules]]":
        in_rules = True
        continue
    if stripped.startswith("[") and stripped.endswith("]"):
        in_rules = False
        continue
    if in_rules:
        match = re.match(r'^name\s*=\s*"([^"]+)"\s*$', stripped)
        if match:
            rule_names.append(match.group(1))
            in_rules = False

if len(rule_names) != len(set(rule_names)):
    sys.exit("duplicate rule names in main.oxoflow")
scope = meta.get("scope", [])
if meta.get("rule_count") != len(rule_names):
    sys.exit("metadata.json rule_count {} != {} workflow rules".format(
        meta.get("rule_count"), len(rule_names)))
if set(scope) != set(rule_names):
    missing = sorted(set(rule_names) - set(scope))
    extra = sorted(set(scope) - set(rule_names))
    sys.exit("metadata.json scope mismatch: missing={} extra={}".format(missing, extra))
if len(scope) != len(set(scope)):
    sys.exit("metadata.json scope has duplicate entries")
print("metadata.json: {} rules, scope matches rule names".format(len(rule_names)))
PY

echo "==> dry-run with default config"
"$OXO" dry-run main.oxoflow --samples first:1 > "$TMPOXO/dryrun.txt" 2>&1
grep -qE "would (execute|run)" "$TMPOXO/dryrun.txt"

echo "==> dry-run: track inputs never expand over the derived samples_list/pair IDs"
"$OXO" dry-run main.oxoflow > "$TMPOXO/dryrun-full.txt" 2>&1
if grep -qE 'bigWigs/chr1-1000-2000\.bw|merged_bams/chr1-1000-2000\.bam' "$TMPOXO/dryrun-full.txt"; then
  echo "pair ID leaked into track inputs"; exit 1
fi
if grep -q "workflow-level inputs missing" "$TMPOXO/dryrun-full.txt"; then
  echo "workflow-level missing inputs on default plan"; exit 1
fi

echo "==> dry-run: samples_cohort override is accepted but desyncs track consumers (documented warning)"
"$OXO" dry-run main.oxoflow plot_enabled=true samples_cohort=baz > "$TMPOXO/cohort-override.txt" 2>&1
grep -q "merge_bams_cohort_treated" "$TMPOXO/cohort-override.txt" || { echo "bulk merge fan-out changed under samples_cohort override"; exit 1; }
grep -q "merge_bams_cohort_untreated" "$TMPOXO/cohort-override.txt" || { echo "bulk merge fan-out changed under samples_cohort override"; exit 1; }
grep -q "results/genome_tracks/bigWigs/baz.bw" "$TMPOXO/cohort-override.txt" || { echo "samples_cohort override no longer switches track bigWig inputs"; exit 1; }
grep -q "results/genome_tracks/merged_bams/baz.bam" "$TMPOXO/cohort-override.txt" || { echo "samples_cohort override no longer switches igv track inputs"; exit 1; }

echo "==> dry-run: single-cell path active (fixture default sc_enabled = true)"
for inst in split_sc_bam_sinto_sc_sample_sc1 split_sc_bam_sinto_sc_sample_sc2 \
            split_sc_bam_sc_sample_sc1_sc_group_g1 split_sc_bam_sc_sample_sc1_sc_group_g2 \
            split_sc_bam_sc_sample_sc2_sc_group_g1 split_sc_bam_sc_sample_sc2_sc_group_g2 \
            merge_sc_bams_sc_group_g1 merge_sc_bams_sc_group_g2 \
            coverage_sc_sc_group_g1 coverage_sc_sc_group_g2; do
  grep -q "$inst" "$TMPOXO/dryrun-full.txt" || { echo "missing sc instance: $inst"; exit 1; }
done

echo "==> dry-run: sc_enabled = false sc_groups= skips the sc chain cleanly"
"$OXO" dry-run main.oxoflow sc_enabled=false sc_groups= > "$TMPOXO/nosc.txt" 2>&1
for inst in split_sc_bam_sinto_sc_sample_sc1 split_sc_bam_sinto_sc_sample_sc2 \
            split_sc_bam_sc_sample_sc1_sc_group_g1 split_sc_bam_sc_sample_sc1_sc_group_g2 \
            split_sc_bam_sc_sample_sc2_sc_group_g1 split_sc_bam_sc_sample_sc2_sc_group_g2 \
            merge_sc_bams_sc_group_g1 merge_sc_bams_sc_group_g2 \
            coverage_sc_sc_group_g1 coverage_sc_sc_group_g2; do
  grep -q "$inst  \[skip: when condition false\]" "$TMPOXO/nosc.txt" || { echo "$inst not skipped with sc_enabled=false"; exit 1; }
done
if grep -E 'split_sc_bam|merge_sc_bams|coverage_sc' "$TMPOXO/nosc.txt" | grep -q '\[run:'; then
  echo "sc rule still running with sc_enabled=false"; exit 1
fi
if grep -qE '^\s+input .*: .*/(g1|g2)\.(bw|bam)' "$TMPOXO/nosc.txt"; then
  echo "track consumers still require sc inputs with sc_enabled=false sc_groups="; exit 1
fi

echo "==> own-data no-sc path validates/plans with kept [[values]] (sc_enabled=false, sc_groups=, sc_samples=)"
NOSC_DIR="$TMPOXO/nosc-own"
stage_workdir "$NOSC_DIR"
NOSC_WF="$NOSC_DIR/main.oxoflow"
python3 - "$NOSC_WF" <<'PY'
import sys
src = open("main.oxoflow").read()
for old, new in (
        ("sc_enabled = true", "sc_enabled = false"),
        ('sc_groups = "g1,g2"', 'sc_groups = ""'),
        ('sc_samples = "sc1,sc2"', 'sc_samples = ""')):
    assert old in src, old
    src = src.replace(old, new, 1)
assert 'name = "sc_sample"' in src and 'name = "sc_group"' in src
open(sys.argv[1], "w").write(src)
PY
"$OXO" validate "$NOSC_WF" > "$TMPOXO/nosc-own-validate.txt" 2>&1
"$OXO" dry-run "$NOSC_WF" > "$TMPOXO/nosc-own-dryrun.txt" 2>&1
if grep -q "workflow-level inputs missing" "$TMPOXO/nosc-own-dryrun.txt"; then
  echo "own-data no-sc plan has missing staged workflow inputs"; exit 1
fi
for inst in split_sc_bam_sinto_sc_sample_sc1 split_sc_bam_sinto_sc_sample_sc2 \
            split_sc_bam_sc_sample_sc1_sc_group_g1 split_sc_bam_sc_sample_sc1_sc_group_g2 \
            split_sc_bam_sc_sample_sc2_sc_group_g1 split_sc_bam_sc_sample_sc2_sc_group_g2 \
            merge_sc_bams_sc_group_g1 merge_sc_bams_sc_group_g2 \
            coverage_sc_sc_group_g1 coverage_sc_sc_group_g2; do
  grep -q "$inst  \[skip: when condition false\]" "$TMPOXO/nosc-own-dryrun.txt" || { echo "$inst not skipped in own-data no-sc plan"; exit 1; }
done
if grep -E 'split_sc_bam|merge_sc_bams|coverage_sc' "$TMPOXO/nosc-own-dryrun.txt" | grep -q '\[run:'; then
  echo "own-data no-sc plan still runs an sc rule"; exit 1
fi
if grep -qE '^\s+input .*: .*/(g1|g2)\.(bw|bam)' "$TMPOXO/nosc-own-dryrun.txt"; then
  echo "own-data no-sc plan still requires sc inputs"; exit 1
fi
# Negative guard: deleting the [[values]] blocks (the old README advice) fails
# validate with E003, which is why the guide says to keep them in place.
NOSC_BAD_DIR="$TMPOXO/nosc-removed-values"
stage_workdir "$NOSC_BAD_DIR"
NOSC_BAD="$NOSC_BAD_DIR/main.oxoflow"
python3 - "$NOSC_WF" "$NOSC_BAD" <<'PY'
import re
import sys
src = open(sys.argv[1]).read()
for name in ("sc_sample", "sc_group"):
    src, n = re.subn(r'\[\[values\]\]\nname = "%s"\nvalues = \[[^\]]*\]\n\n' % name, '', src)
    assert n == 1, name
open(sys.argv[2], "w").write(src)
PY
if "$OXO" validate "$NOSC_BAD" > "$TMPOXO/nosc-removed-values.txt" 2>&1; then
  echo "removing [[values]] unexpectedly passed validation"; exit 1
fi
grep -q "E003" "$TMPOXO/nosc-removed-values.txt" || { echo "removing [[values]] did not report E003"; exit 1; }
if grep -q "E019" "$TMPOXO/nosc-removed-values.txt"; then
  echo "removed-[[values]] validation hit missing staged env files (E019)"; exit 1
fi

echo "==> dry-run: plot_tracks opt-in (plot_enabled=true) runs both gene + region pairs"
"$OXO" dry-run main.oxoflow plot_enabled=true > "$TMPOXO/plot-dryrun.txt" 2>&1
grep -q "plot_tracks_Tmem26  \[run:" "$TMPOXO/plot-dryrun.txt" || { echo "plot_tracks_Tmem26 not in plot run"; exit 1; }
grep -q "plot_tracks_chr1-1000-2000  \[run:" "$TMPOXO/plot-dryrun.txt" || { echo "plot_tracks_chr1-1000-2000 not in plot run"; exit 1; }
if grep -qE 'bigWigs/chr1-1000-2000\.bw' "$TMPOXO/plot-dryrun.txt"; then
  echo "plot_tracks requests pair bigWig"; exit 1
fi

echo "==> dry-run: plot_tracks gated off by default"
for inst in plot_tracks_Tmem26 plot_tracks_chr1-1000-2000; do
  grep -q "$inst  \[skip: when condition false\]" "$TMPOXO/dryrun-full.txt" || { echo "$inst not skipped by default"; exit 1; }
done

echo "==> dry-run: plot_enabled=true with sc_enabled=false sc_groups= uses bulk groups only"
"$OXO" dry-run main.oxoflow plot_enabled=true sc_enabled=false sc_groups= > "$TMPOXO/plot-nosc.txt" 2>&1
grep -q "plot_tracks_Tmem26  \[run:" "$TMPOXO/plot-nosc.txt" || { echo "plot_tracks_Tmem26 not running without sc"; exit 1; }
if grep -qE 'input .*: .*/(g1|g2)\.(bw|bam)' "$TMPOXO/plot-nosc.txt"; then
  echo "plot without sc still requires sc inputs"; exit 1
fi

echo "==> dry-run: IGV rules deactivated by default (upstream parity)"
grep -q "make_bed  \[skip: when condition false\]" "$TMPOXO/dryrun-full.txt" || { echo "make_bed not skipped by default"; exit 1; }
grep -q "igv_report  \[skip: when condition false\]" "$TMPOXO/dryrun-full.txt" || { echo "igv_report not skipped by default"; exit 1; }

echo "==> dry-run: env_export rules skipped by default (opt-in, default graph unchanged)"
for inst in env_export_pygenometracks env_export_sinto env_export_igv_reports; do
  grep -q "$inst  \[skip: when condition false\]" "$TMPOXO/dryrun-full.txt" || { echo "$inst not skipped by default"; exit 1; }
done

echo "==> dry-run: IGV path opt-in (igv_report_enabled = true, -t igv_report)"
"$OXO" dry-run main.oxoflow -t igv_report igv_report_enabled=true > "$TMPOXO/igv-dryrun.txt" 2>&1
grep -q "make_bed  \[run:" "$TMPOXO/igv-dryrun.txt" || { echo "make_bed not in igv run"; exit 1; }
grep -q "igv_report  \[run:" "$TMPOXO/igv-dryrun.txt" || { echo "igv_report not in igv run"; exit 1; }
grep -qE 'merged_bams/(g1|g2|treated|untreated)\.bam' "$TMPOXO/igv-dryrun.txt" || { echo "igv_report missing track groups"; exit 1; }
if grep -qE 'merged_bams/chr1-1000-2000\.bam' "$TMPOXO/igv-dryrun.txt"; then
  echo "igv_report requests pair BAM"; exit 1
fi

echo "==> dry-run: env_export path opt-in (env_export_enabled = true, -t env_export_pygenometracks)"
"$OXO" dry-run main.oxoflow -t env_export_pygenometracks env_export_enabled=true > "$TMPOXO/env-dryrun.txt" 2>&1
grep -q "env_export_pygenometracks  \[run:" "$TMPOXO/env-dryrun.txt" || { echo "env_export_pygenometracks not in env run"; exit 1; }

echo "==> own-data config_export with CLI overrides exports static [config] defaults"
OWN_DATA="$TMPOXO/own-data"
stage_workdir "$OWN_DATA"
cp main.oxoflow "$OWN_DATA/main.oxoflow"
"$OXO" run "$OWN_DATA/main.oxoflow" --workdir "$OWN_DATA" --skip-env-setup \
  -t config_export --arg project_name=myName --arg email=override@example.org \
  > "$TMPOXO/config-override-run.txt" 2>&1
python3 - "$OWN_DATA/results/genome_tracks/configs/myName_config.yaml" <<'PY'
import json
import sys
cfg = json.load(open(sys.argv[1]))
assert cfg["project_name"] == "myData", cfg["project_name"]
assert cfg["email"] == "your.email@example.com", cfg["email"]
assert cfg["result_path"] == "results", cfg["result_path"]
PY

echo "==> debug: extra [[sample_groups]] entries merge/cover but stay out of hub/plots/IGV"
EXTRA_DIR="$TMPOXO/extra-groups"
stage_workdir "$EXTRA_DIR"
EXTRA_WF="$EXTRA_DIR/main.oxoflow"
python3 - "$EXTRA_WF" <<'PY'
import sys
src = open("main.oxoflow").read()
marker = '[[values]]\nname = "sc_sample"'
assert marker in src
src = src.replace(marker, '[[sample_groups]]\nname = "batch"\nsamples = ["batchA"]\n\n' + marker, 1)
src = src.replace('plot_enabled = false', 'plot_enabled = true', 1)
src = src.replace('igv_report_enabled = false', 'igv_report_enabled = true', 1)
open(sys.argv[1], "w").write(src)
PY
"$OXO" validate "$EXTRA_WF" > "$TMPOXO/extra-validate.txt" 2>&1
"$OXO" debug "$EXTRA_WF" > "$TMPOXO/extra-debug.txt" 2>&1
grep -q "── Rule: merge_bams_batch_batchA " "$TMPOXO/extra-debug.txt" || { echo "extra group not merged"; exit 1; }
grep -q "── Rule: coverage_batch_batchA " "$TMPOXO/extra-debug.txt" || { echo "extra group not covered"; exit 1; }
for r in ucsc_hub plot_tracks_Tmem26 igv_report; do
  block=$(rule_block "$r" "$TMPOXO/extra-debug.txt")
  if [ -z "$block" ]; then echo "$r missing from debug output"; exit 1; fi
  case "$r" in
    igv_report)
      printf '%s\n' "$block" | grep -F >/dev/null 'results/genome_tracks/merged_bams/untreated.bam results/genome_tracks/merged_bams/treated.bam results/genome_tracks/merged_bams/g1.bam results/genome_tracks/merged_bams/g2.bam' || { echo "$r track inputs changed"; exit 1; }
      ;;
    *)
      printf '%s\n' "$block" | grep -F >/dev/null '"untreated,treated" "g1,g2"' || { echo "$r track groups changed"; exit 1; }
      ;;
  esac
  if printf '%s\n' "$block" | grep -v 'Dependencies:' | grep -F >/dev/null 'batchA'; then
    echo "$r includes extra [[sample_groups]] entry"; exit 1
  fi
done

echo "==> debug: expanded commands contain no literal {wildcards}"
"$OXO" debug main.oxoflow > "$TMPOXO/debug.txt" 2>&1
grep -qE '\{(sample|pair_id|sc_sample|sc_group|config\.)' "$TMPOXO/debug.txt" && { echo "unexpanded wildcards in debug output"; exit 1; } || true
if grep -qE '\{\{|\}\}' "$TMPOXO/debug.txt"; then
  echo "double braces in rendered shell output"; exit 1
fi

echo "==> debug: every ported rule instance present"
for inst in merge_bams_cohort_untreated merge_bams_cohort_treated \
            coverage_cohort_untreated coverage_cohort_treated \
            plot_tracks_Tmem26 plot_tracks_chr1-1000-2000 ucsc_hub \
            split_sc_bam_sinto_sc_sample_sc1 split_sc_bam_sinto_sc_sample_sc2 \
            split_sc_bam_sc_sample_sc1_sc_group_g1 split_sc_bam_sc_sample_sc1_sc_group_g2 \
            split_sc_bam_sc_sample_sc2_sc_group_g1 split_sc_bam_sc_sample_sc2_sc_group_g2 \
            validate_bulk_samples_cohort_untreated \
            validate_bulk_samples_cohort_treated \
            merge_sc_bams_sc_group_g1 merge_sc_bams_sc_group_g2 \
            coverage_sc_sc_group_g1 coverage_sc_sc_group_g2 \
            annotate_genes annot_export gene_list_export config_export \
            make_bed igv_report \
            env_export_pygenometracks env_export_sinto env_export_igv_reports; do
  grep -q "$inst" "$TMPOXO/debug.txt" || { echo "missing instance: $inst"; exit 1; }
done

echo "==> debug: single-cell split runs sinto ONCE per sample (no per-group race)"
sinto_hits=$(grep -c '^sinto filterbarcodes ' "$TMPOXO/debug.txt" || true)
[ "$sinto_hits" -eq 2 ] || { echo "expected 2 sinto invocations (one per sc_sample), found $sinto_hits"; exit 1; }
for s in sc1 sc2; do
  block=$(rule_block "split_sc_bam_sinto_sc_sample_$s" "$TMPOXO/debug.txt")
  printf '%s\n' "$block" | grep -F >/dev/null "outdir=results/genome_tracks/sc_sinto/$s/" || { echo "staging $s missing per-sample outdir"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null 'sinto filterbarcodes' || { echo "staging $s missing sinto"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null 'samtools index "$outdir/_stage/input.bam"' || { echo "staging $s does not index its staged input once"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null 'samtools view -H "$outdir/_stage/input.bam" | samtools view -b -o "$file" -' || { echo "staging $s missing header-only placeholder"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null '[ -n "$groups" ]' || { echo "staging $s missing empty sc_groups guard"; exit 1; }
done
for pair in sc1_g1 sc1_g2 sc2_g1 sc2_g2; do
  sample=${pair%%_*}
  group=${pair##*_}
  inst="split_sc_bam_sc_sample_${sample}_sc_group_${group}"
  block=$(rule_block "$inst" "$TMPOXO/debug.txt")
  if printf '%s\n' "$block" | grep -F >/dev/null 'sinto filterbarcodes'; then echo "$inst still runs sinto"; exit 1; fi
  if printf '%s\n' "$block" | grep -F >/dev/null 'samtools index'; then echo "$inst still indexes the input BAM"; exit 1; fi
  printf '%s\n' "$block" | grep -F >/dev/null "Outputs: [\"results/genome_tracks/sc_bams/$sample/$group.bam\"]" || { echo "$inst output contract changed"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null "stage=results/genome_tracks/sc_sinto/$sample/" || { echo "$inst does not read its sample staging dir"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null 'samtools quickcheck "$out"' || { echo "$inst does not validate its published BAM"; exit 1; }
done
if grep -F >/dev/null 'samtools index test/fixtures/sc_bams' "$TMPOXO/debug.txt"; then
  echo "input fixture BAM indexed in place"; exit 1
fi
for grp in g1 g2; do
  block=$(rule_block "merge_sc_bams_sc_group_$grp" "$TMPOXO/debug.txt")
  printf '%s\n' "$block" | grep -F >/dev/null 'samples="sc1,sc2"' || { echo "merge_sc_bams $grp sample list contract changed"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null "bam=\"results/genome_tracks/sc_bams/\$s/$grp.bam\"" || { echo "merge_sc_bams $grp does not build exact sc_samples paths"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null 'samtools merge -@ 4 "$out" "${bamlist[@]}"' || { echo "merge_sc_bams $grp merge invocation changed"; exit 1; }
  if printf '%s\n' "$block" | grep -F >/dev/null 'sc_bams/*/'; then
    echo "merge_sc_bams $grp still scans a broad sc_bams glob"; exit 1
  fi
done

echo "==> debug: merge shells fail fast, clear stale outputs and validate"
for r in merge_bams_cohort_untreated merge_bams_cohort_treated \
         merge_sc_bams_sc_group_g1 merge_sc_bams_sc_group_g2; do
  block=$(rule_block "$r" "$TMPOXO/debug.txt")
  for pat in 'set -euo pipefail' 'rm -f "$out" "$out.bai"' 'samtools quickcheck "$out"' \
             'samtools index -@ 4 -b "$out"' '[ -s "$out.bai" ]'; do
    printf '%s\n' "$block" | grep -F >/dev/null "$pat" || { echo "$r missing strict shell step: $pat"; exit 1; }
  done
done

echo "==> debug: coverage shells are strict, clear stale outputs and validate"
for r in coverage_cohort_untreated coverage_cohort_treated \
         coverage_sc_sc_group_g1 coverage_sc_sc_group_g2; do
  block=$(rule_block "$r" "$TMPOXO/debug.txt")
  for pat in 'set -euo pipefail' 'rm -f "$out" "$log"' \
             'if ! bamCoverage --bam' '[ -s "$out" ]'; do
    printf '%s\n' "$block" | grep -F >/dev/null "$pat" || { echo "$r missing fail-closed step: $pat"; exit 1; }
  done
done

echo "==> debug: bulk-sample validation guard present on every selected bulk sample"
for r in validate_bulk_samples_cohort_untreated validate_bulk_samples_cohort_treated; do
  block=$(rule_block "$r" "$TMPOXO/debug.txt")
  printf '%s\n' "$block" | grep -F >/dev/null 'is a configured pair ID' || { echo "$r missing pair-ID validation guard"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null 'python3 scripts/export_config.py --sc-group-names main.oxoflow' || { echo "$r missing sc-group validation helper"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null 'collides with a single-cell group' || { echo "$r missing sc-group validation guard"; exit 1; }
  guard_line=$(printf '%s\n' "$block" | grep -n 'is a configured pair ID' | cut -d: -f1)
  mkdir_line=$(printf '%s\n' "$block" | grep -n 'mkdir -p' | head -1 | cut -d: -f1)
  [ -n "$guard_line" ] && [ -n "$mkdir_line" ] && [ "$guard_line" -lt "$mkdir_line" ] || { echo "$r validation guard must precede marker creation"; exit 1; }
done

echo "==> debug: bulk rules fail closed on pair-ID/sc-group collisions before stale clearing"
for r in merge_bams_cohort_untreated coverage_cohort_untreated; do
  block=$(rule_block "$r" "$TMPOXO/debug.txt")
  printf '%s\n' "$block" | grep -F >/dev/null 'is a configured pair ID' || { echo "$r missing pair-ID guard"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null 'python3 scripts/export_config.py --sc-group-names main.oxoflow' || { echo "$r missing bulk/sc guard helper"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null 'collides with a single-cell group' || { echo "$r missing bulk/sc collision guard"; exit 1; }
  pair_line=$(printf '%s\n' "$block" | grep -n 'is a configured pair ID' | cut -d: -f1)
  guard_line=$(printf '%s\n' "$block" | grep -n 'collides with a single-cell group' | cut -d: -f1)
  rm_line=$(printf '%s\n' "$block" | grep -n 'rm -f "$out"' | head -1 | cut -d: -f1)
  [ -n "$pair_line" ] && [ -n "$guard_line" ] && [ -n "$rm_line" ] && [ "$pair_line" -lt "$rm_line" ] && [ "$guard_line" -lt "$rm_line" ] || { echo "$r bulk guards must precede stale-output removal"; exit 1; }
done

echo "==> debug: bamCoverage uses rule threads (4), never -p max"
for r in coverage_cohort_untreated coverage_cohort_treated \
         coverage_sc_sc_group_g1 coverage_sc_sc_group_g2; do
  block=$(rule_block "$r" "$TMPOXO/debug.txt")
  printf '%s\n' "$block" | grep -F >/dev/null -- '--effectiveGenomeSize 2407883318 -p 4 -o "$out"' || { echo "$r missing bamCoverage -p {threads}"; exit 1; }
  if printf '%s\n' "$block" | grep -F >/dev/null -- '-p max'; then echo "$r still uses bamCoverage -p max"; exit 1; fi
done

echo "==> debug: sc rules guard against bulk group-name collisions before deleting outputs"
for r in merge_sc_bams_sc_group_g1 merge_sc_bams_sc_group_g2 \
         coverage_sc_sc_group_g1 coverage_sc_sc_group_g2; do
  block=$(rule_block "$r" "$TMPOXO/debug.txt")
  printf '%s\n' "$block" | grep -F >/dev/null 'python3 scripts/export_config.py --runtime-bulk-samples main.oxoflow "$all_samples" "$pair_ids"' || { echo "$r missing runtime/declared bulk-sample guard helper"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null 'pair_id $_p collides with a bulk sample name' || { echo "$r missing pair/bulk overlap fail-closed guard"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null 'runtime samples_list/pairs_list overlap' || { echo "$r missing runtime pair/sample ambiguity guard"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null 'all_samples="Tmem26,chr1-1000-2000,treated,untreated"' || { echo "$r missing fallback samples_list guard source"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null 'pair_ids="Tmem26,chr1-1000-2000"' || { echo "$r missing fallback pairs_list guard source"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null 'collides with a bulk group' || { echo "$r missing bulk/sc collision guard"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null 'is a configured pair ID' || { echo "$r missing sc_group/pair-ID guard"; exit 1; }
  printf '%s\n' "$block" | grep -F >/dev/null '_sorted_union' || { echo "$r missing canonical-baseline fallback check"; exit 1; }
  pair_line=$(printf '%s\n' "$block" | grep -n 'is a configured pair ID' | head -1 | cut -d: -f1)
  guard_line=$(printf '%s\n' "$block" | grep -n 'collides with a bulk group' | head -1 | cut -d: -f1)
  rm_line=$(printf '%s\n' "$block" | grep -n 'rm -f "$out"' | head -1 | cut -d: -f1)
  [ -n "$pair_line" ] && [ -n "$guard_line" ] && [ -n "$rm_line" ] && [ "$pair_line" -lt "$rm_line" ] && [ "$guard_line" -lt "$rm_line" ] || { echo "$r collision guards must precede stale-output removal"; exit 1; }
done

echo "==> debug: plot_tracks uses bulk+sc track groups, never derived samples_list"
plot_block=$(rule_block "plot_tracks_Tmem26" "$TMPOXO/debug.txt")
printf '%s\n' "$plot_block" | grep -F >/dev/null 'printf '\''%s,%s\n'\'' "untreated,treated" "g1,g2"' || { echo "plot_tracks group source changed"; exit 1; }
printf '%s\n' "$plot_block" | grep -F >/dev/null -- '--color-palette "${palette[@]}"' || { echo "plot_tracks palette args changed"; exit 1; }
printf '%s\n' "$plot_block" | grep -F >/dev/null 'missing/empty bigWig for track group' || { echo "plot_tracks missing bigWig guard"; exit 1; }
if printf '%s\n' "$plot_block" | grep -F >/dev/null 'samples_list'; then echo "plot_tracks still uses samples_list"; exit 1; fi
if printf '%s\n' "$plot_block" | grep -F >/dev/null 'bigWigs/chr1-1000-2000.bw'; then echo "plot_tracks asks for pair bigWig"; exit 1; fi

echo "==> debug: ucsc_hub uses bulk+sc track groups and clears stale outputs"
ucsc_block=$(rule_block "ucsc_hub" "$TMPOXO/debug.txt")
printf '%s\n' "$ucsc_block" | grep -F >/dev/null 'printf '\''%s,%s\n'\'' "untreated,treated" "g1,g2"' || { echo "ucsc_hub group source changed"; exit 1; }
printf '%s\n' "$ucsc_block" | grep -F >/dev/null -- '--groups "$groups"' || { echo "ucsc_hub groups argument changed"; exit 1; }
printf '%s\n' "$ucsc_block" | grep -F >/dev/null 'rm -f "$hubdir/genomes.txt"' || { echo "ucsc_hub missing stale output clear"; exit 1; }
if printf '%s\n' "$ucsc_block" | grep -F >/dev/null 'samples_list'; then echo "ucsc_hub still uses samples_list"; exit 1; fi

echo "==> debug: IGV + make_bed shells render track groups, strict mode, no stale masking"
igv_block=$(rule_block "igv_report" "$TMPOXO/debug.txt")
for pat in 'set -euo pipefail' 'rm -f "$out" "$out.tmp"' \
           'create_report "$bed" --genome mm10 --tracks "${bam_args[@]}" --output "$out"' \
           "grep -qi '<html'"; do
  printf '%s\n' "$igv_block" | grep -F >/dev/null "$pat" || { echo "igv_report missing fail-closed step: $pat"; exit 1; }
done
printf '%s\n' "$igv_block" | grep -F >/dev/null 'results/genome_tracks/merged_bams/untreated.bam results/genome_tracks/merged_bams/treated.bam results/genome_tracks/merged_bams/g1.bam results/genome_tracks/merged_bams/g2.bam' || { echo "igv_report track input list changed"; exit 1; }
if printf '%s\n' "$igv_block" | grep -F >/dev/null 'chr1-1000-2000'; then echo "igv_report requests pair BAM"; exit 1; fi
bed_block=$(rule_block "make_bed" "$TMPOXO/debug.txt")
printf '%s\n' "$bed_block" | grep -F >/dev/null 'NF != 6' || { echo "make_bed missing input row validation"; exit 1; }
printf '%s\n' "$bed_block" | grep -F >/dev/null 'NF == 6' || { echo "make_bed projection changed"; exit 1; }
printf '%s\n' "$bed_block" | grep -F >/dev/null 'NF != 4' || { echo "make_bed missing BED4 validation"; exit 1; }

echo "==> debug: env_export shells clear stale output and validate"
for r in env_export_pygenometracks env_export_sinto env_export_igv_reports; do
  block=$(rule_block "$r" "$TMPOXO/debug.txt")
  for pat in 'set -euo pipefail' 'rm -f "$out"' 'conda env export > "$out"' "grep -q '^name:'"; do
    printf '%s\n' "$block" | grep -F >/dev/null "$pat" || { echo "$r missing fail-closed step: $pat"; exit 1; }
  done
done

echo "==> unit/audit tests (annotate_genes, ucsc_hub, export_config, env pins, metadata)"
python3 -B -m unittest discover -s test -p 'test_*.py' -v

echo "==> offline env/pip closure audit (deterministic)"
python3 -B test/check_env_solve.py --offline

echo "==> linux-64 conda env solvability (skips only if conda/network absent)"
python3 -B test/check_env_solve.py

echo "==> execute rendered rule shells with deterministic stubs + mutation checks"
OXO="$OXO" python3 -B test/run_rules.py

echo "==> real-engine external --workdir and runtime --samples checks (stubs; envs removed in temp copy)"
OXO="$OXO" python3 -B test/engine_workdir_checks.py

echo "PASS"
