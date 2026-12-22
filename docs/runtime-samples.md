# Runtime sample sheets and collision guards

Bulk groups come from the `[[sample_groups]]` block in `main.oxoflow`; single-cell
samples/groups come from `[[values]]` `sc_sample` / `sc_group`
(`config.sc_samples` and `config.sc_groups` must list the same values); plot
targets come from `[[pairs]]` (`pair_id` must appear in `gene_list`).
The annotation CSV (`sample_annotation`) is copied by `annot_export` as a
documentation record and does **not** drive the rule graph.

The engine derives `config.samples_list` from `[[sample_groups]]` and
`[[pairs]]` (so it also contains pair IDs), and runtime `--samples` sheets or
filters can add/select bulk samples. Track consumers (`plot_tracks`,
`ucsc_hub`, `igv_report`) therefore expand over `config.samples_cohort` and
`config.sc_groups`, never `config.samples_list`.

## Guards

- `validate_bulk_samples` runs per selected bulk sample (including runtime
  sheet groups) and is a `depends_on` of `merge_bams`, `coverage`,
  `merge_sc_bams` and `coverage_sc`. It fails closed before any guarded rule
  runs when `{sample}` is a configured pair ID or collides with an
  emitted/declared sc group (`export_config.py --sc-group-names`; skipped when
  `sc_enabled=false`), otherwise writes
  `results/genome_tracks/guard/{sample}.ok`.
- Bulk rules (`merge_bams`, `coverage`) declare `main.oxoflow` and
  `scripts/export_config.py` as inputs, reject a runtime `{sample}` equal to a
  pair ID, compare `{sample}` against emitted/declared sc groups, and fail
  closed before any deletion; both bulk and sc sides guard before deletion,
  with runtime `--samples` reconciliation.
- Single-cell rules (`merge_sc_bams`, `coverage_sc`) reject an `sc_group` equal
  to a pair ID before any `mkdir`/`rm` and call
  `export_config.py --runtime-bulk-samples main.oxoflow "$all_samples" "$pair_ids"`
  to reconcile declared and engine-rendered runtime bulk samples. They reject a
  bulk/sc group collision, pair_id/bulk-sample overlap (including all-pair
  runtime sheets), duplicate identifiers, undeclared runtime pair IDs, and
  non-enumerable discovery sources (`sample_groups_file`, `sample_pattern`,
  `pairs_file`, `pairs_pattern`).
- Baseline declarations in canonical engine order yield the explicit bulk
  names; runtime overrides/filters are authoritative bulk samples. When
  `sc_enabled=false`, clear `sc_groups` as well (`sc_groups=`) so track
  consumers only wait for bulk outputs.
- `export_config.py` also provides `--bulk-samples WORKFLOW` and
  `--sc-group-names WORKFLOW`, and falls back to an embedded stdlib TOML reader
  on Python < 3.11.

Extracted shells outside a workflow tree use a conservative fallback: overlap
is accepted only when the rendered `samples_list` is exactly the canonical
lexicographically sorted union of `config.samples_cohort` + pair IDs (then
pair IDs are subtracted); any other overlap fails closed.
