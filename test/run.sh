#!/usr/bin/env bash
# Acceptance test for oxo-flow-genome-tracks port (epigen/genome_tracks v2.0.5).
# Usage: ./test/run.sh            (uses ./main.oxoflow)
set -euo pipefail
cd "$(dirname "$0")/.."
OXO=${OXO:-oxo-flow}

# Print one rule instance's block from an `oxo-flow debug` dump.
rule_block() {
  awk -v needle="Rule: $1 " '
    /^── Rule: / { inblock = (index($0, needle) > 0); next }
    inblock
  ' "$2"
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
# Engine headline wording changed in oxo-flow 0.20.1 (Traitome/oxo-flow#432):
# the old "DAG: (dry-run) N rules would execute" became
# "Plan: would run: N | skip: M | completed: K". Accept either so CI passes
# with both the latest release and older pins.
"$OXO" dry-run main.oxoflow --samples first:1 > /tmp/oxo-dryrun-$$.txt 2>&1
grep -qE "would (execute|run)" /tmp/oxo-dryrun-$$.txt

echo "==> dry-run: single-cell path active (fixture default sc_enabled = true)"
for inst in split_sc_bam_sinto_sc_sample_sc1 split_sc_bam_sinto_sc_sample_sc2 \
            split_sc_bam_sc_sample_sc1_sc_group_g1 split_sc_bam_sc_sample_sc1_sc_group_g2 \
            split_sc_bam_sc_sample_sc2_sc_group_g1 split_sc_bam_sc_sample_sc2_sc_group_g2 \
            merge_sc_bams_sc_group_g1 merge_sc_bams_sc_group_g2 \
            coverage_sc_sc_group_g1 coverage_sc_sc_group_g2; do
  grep -q "$inst" /tmp/oxo-dryrun-$$.txt || { echo "missing sc instance: $inst"; exit 1; }
done

echo "==> dry-run: sc_enabled = false skips the whole single-cell chain"
"$OXO" dry-run main.oxoflow sc_enabled=false > /tmp/oxo-nosc-dryrun-$$.txt 2>&1
for inst in split_sc_bam_sinto_sc_sample_sc1 split_sc_bam_sinto_sc_sample_sc2 \
            split_sc_bam_sc_sample_sc1_sc_group_g1 split_sc_bam_sc_sample_sc1_sc_group_g2 \
            split_sc_bam_sc_sample_sc2_sc_group_g1 split_sc_bam_sc_sample_sc2_sc_group_g2 \
            merge_sc_bams_sc_group_g1 merge_sc_bams_sc_group_g2 \
            coverage_sc_sc_group_g1 coverage_sc_sc_group_g2; do
  grep -q "$inst  \[skip: when condition false\]" /tmp/oxo-nosc-dryrun-$$.txt || { echo "$inst not skipped with sc_enabled=false"; exit 1; }
done
if grep -E 'split_sc_bam|merge_sc_bams|coverage_sc' /tmp/oxo-nosc-dryrun-$$.txt | grep -q '\[run:'; then
  echo "sc rule still running with sc_enabled=false"; exit 1
fi

echo "==> dry-run: IGV rules deactivated by default (upstream parity)"
grep -q "make_bed  \[skip: when condition false\]" /tmp/oxo-dryrun-$$.txt || { echo "make_bed not skipped by default"; exit 1; }
grep -q "igv_report  \[skip: when condition false\]" /tmp/oxo-dryrun-$$.txt || { echo "igv_report not skipped by default"; exit 1; }

echo "==> dry-run: env_export rules skipped by default (opt-in, default graph unchanged)"
for inst in env_export_pygenometracks env_export_sinto env_export_igv_reports; do
  grep -q "$inst  \[skip: when condition false\]" /tmp/oxo-dryrun-$$.txt || { echo "$inst not skipped by default"; exit 1; }
done

echo "==> dry-run: IGV path opt-in (igv_report_enabled = true, -t igv_report)"
"$OXO" dry-run main.oxoflow -t igv_report igv_report_enabled=true > /tmp/oxo-igv-dryrun-$$.txt 2>&1
grep -q "make_bed  \[run:" /tmp/oxo-igv-dryrun-$$.txt || { echo "make_bed not in igv run"; exit 1; }
grep -q "igv_report  \[run:" /tmp/oxo-igv-dryrun-$$.txt || { echo "igv_report not in igv run"; exit 1; }

echo "==> dry-run: env_export path opt-in (env_export_enabled = true, -t env_export_pygenometracks)"
"$OXO" dry-run main.oxoflow -t env_export_pygenometracks env_export_enabled=true > /tmp/oxo-env-dryrun-$$.txt 2>&1
grep -q "env_export_pygenometracks  \[run:" /tmp/oxo-env-dryrun-$$.txt || { echo "env_export_pygenometracks not in env run"; exit 1; }

echo "==> debug: expanded commands contain no literal {wildcards}"
"$OXO" debug main.oxoflow > /tmp/oxo-debug-$$.txt 2>&1
grep -qE '\{(sample|pair_id|sc_sample|sc_group|config\.)' /tmp/oxo-debug-$$.txt && { echo "unexpanded wildcards in debug output"; exit 1; } || true

echo "==> debug: every ported rule instance present"
for inst in merge_bams_cohort_untreated merge_bams_cohort_treated \
            coverage_cohort_untreated coverage_cohort_treated \
            plot_tracks_chr1-1000-2000 ucsc_hub \
            split_sc_bam_sinto_sc_sample_sc1 split_sc_bam_sinto_sc_sample_sc2 \
            split_sc_bam_sc_sample_sc1_sc_group_g1 split_sc_bam_sc_sample_sc1_sc_group_g2 \
            split_sc_bam_sc_sample_sc2_sc_group_g1 split_sc_bam_sc_sample_sc2_sc_group_g2 \
            merge_sc_bams_sc_group_g1 merge_sc_bams_sc_group_g2 \
            coverage_sc_sc_group_g1 coverage_sc_sc_group_g2 \
            annotate_genes annot_export gene_list_export config_export \
            env_export_pygenometracks env_export_sinto env_export_igv_reports; do
  grep -q "$inst" /tmp/oxo-debug-$$.txt || { echo "missing instance: $inst"; exit 1; }
done

echo "==> debug: single-cell split runs sinto ONCE per sample (no per-group race)"
sinto_hits=$(grep -c '^sinto filterbarcodes ' /tmp/oxo-debug-$$.txt || true)
[ "$sinto_hits" -eq 2 ] || { echo "expected 2 sinto invocations (one per sc_sample), found $sinto_hits"; exit 1; }
for s in sc1 sc2; do
  block=$(rule_block "split_sc_bam_sinto_sc_sample_$s" /tmp/oxo-debug-$$.txt)
  printf '%s\n' "$block" | grep -Fq "outdir=results/genome_tracks/sc_sinto/$s/" || { echo "staging $s missing per-sample outdir"; exit 1; }
  printf '%s\n' "$block" | grep -Fq 'sinto filterbarcodes' || { echo "staging $s missing sinto"; exit 1; }
  printf '%s\n' "$block" | grep -Fq 'samtools index "$outdir/_stage/input.bam"' || { echo "staging $s does not index its staged input once"; exit 1; }
  printf '%s\n' "$block" | grep -Fq 'samtools view -H "$outdir/_stage/input.bam" | samtools view -b -o "$file" -' || { echo "staging $s missing header-only placeholder"; exit 1; }
  printf '%s\n' "$block" | grep -Fq '[ -n "$groups" ]' || { echo "staging $s missing empty sc_groups guard"; exit 1; }
done
for pair in sc1_g1 sc1_g2 sc2_g1 sc2_g2; do
  sample=${pair%%_*}
  group=${pair##*_}
  inst="split_sc_bam_sc_sample_${sample}_sc_group_${group}"
  block=$(rule_block "$inst" /tmp/oxo-debug-$$.txt)
  if printf '%s\n' "$block" | grep -Fq 'sinto filterbarcodes'; then echo "$inst still runs sinto"; exit 1; fi
  if printf '%s\n' "$block" | grep -Fq 'samtools index'; then echo "$inst still indexes the input BAM"; exit 1; fi
  printf '%s\n' "$block" | grep -Fq "Outputs: [\"results/genome_tracks/sc_bams/$sample/$group.bam\"]" || { echo "$inst output contract changed"; exit 1; }
  printf '%s\n' "$block" | grep -Fq "stage=results/genome_tracks/sc_sinto/$sample/" || { echo "$inst does not read its sample staging dir"; exit 1; }
  printf '%s\n' "$block" | grep -Fq 'samtools quickcheck "$out"' || { echo "$inst does not validate its published BAM"; exit 1; }
done
if grep -Fq 'samtools index test/fixtures/sc_bams' /tmp/oxo-debug-$$.txt; then
  echo "input fixture BAM indexed in place"; exit 1
fi
grep -Fq 'samtools merge -@ 4 "$out" results/genome_tracks/sc_bams/*/g1.bam' /tmp/oxo-debug-$$.txt || { echo "merge_sc_bams g1 input contract changed"; exit 1; }
grep -Fq 'samtools merge -@ 4 "$out" results/genome_tracks/sc_bams/*/g2.bam' /tmp/oxo-debug-$$.txt || { echo "merge_sc_bams g2 input contract changed"; exit 1; }

echo "==> debug: merge shells fail fast, clear stale outputs and validate"
for r in merge_bams_cohort_untreated merge_bams_cohort_treated \
         merge_sc_bams_sc_group_g1 merge_sc_bams_sc_group_g2; do
  block=$(rule_block "$r" /tmp/oxo-debug-$$.txt)
  for pat in 'set -euo pipefail' 'rm -f "$out" "$out.bai"' 'samtools quickcheck "$out"' \
             'samtools index -@ 4 -b "$out"' '[ -s "$out.bai" ]'; do
    printf '%s\n' "$block" | grep -Fq "$pat" || { echo "$r missing strict shell step: $pat"; exit 1; }
  done
done

echo "==> debug: IGV shell renders the sc + bulk track list (igv_report_enabled = true)"
"$OXO" debug main.oxoflow -r igv_report > /tmp/oxo-igv-debug-$$.txt 2>&1
grep -q "create_report results/genome_tracks/genes.bed --genome mm10 --tracks" /tmp/oxo-igv-debug-$$.txt || { echo "igv_report shell not rendered"; exit 1; }

echo "PASS"
