#!/usr/bin/env python3
"""Port of the upstream genome_tracks Snakefile load-time gene annotation logic.

Upstream (workflow/Snakefile + workflow/rules/common.smk):
  * parse_gene():   scan the genome BED for every line whose name (col 4)
                    equals the gene, take the min start and max end across
                    isoforms on ONE chromosome, extend by base_buffer
                    (clamped at 0), count isoforms. A gene name that occurs on
                    multiple chromosomes is rejected as ambiguous rather than
                    merging loci across chromosomes.
  * parse_region(): for "contig:start-end" entries take the coordinates
                    verbatim (any contig name without ':' or whitespace:
                    chrM, chrUn_*, alternate/random contigs, ...),
                    count = 1 (no BED lookup, no base_buffer).
  * genes not found in the BED are dropped and written to
                    {result_path}/genes_not_found.csv (written only when some
                    are missing; a stale file is removed otherwise).
  * gene names with ":" are replaced by "-" (output file naming).

Robustness beyond upstream: the BED may be plain text or gzip-compressed
(detected from the gzip magic bytes, not the file name), comment lines and
space/tab-delimited track/browser header lines and blank lines are skipped,
and malformed records (fewer than 4 columns, non-integer coordinates,
end < start) fail with a clear nonzero error instead of a traceback. A gene
list with no entries or with no gene/region found in the BED fails closed
(the not-found list is still written for diagnosis) rather than emitting an
empty annotation table.

Output: tab-separated table with one row per gene:
        name<TAB>chr<TAB>start<TAB>end<TAB>count<TAB>ymax
The ymax column comes from the gene list CSV (config key 'gene_list').

Usage:
  annotate_genes.py --gene-list FILE.csv --genome-bed FILE.bed[.gz] \
      --base-buffer N --out OUT.tsv --not-found-out OUT.csv
"""
import argparse
import csv
import gzip
import os
import re
import sys

# Any contig name without ':' or whitespace is accepted (chrM, chrUn_*,
# alternate/random contigs, "1" ...), followed by start-end coordinates.
REGION_RE = re.compile(r"^[^:\s]+:([0-9]+)-([0-9]+)$")


class BedFormatError(ValueError):
    """Raised for malformed genome BED input."""


def open_bed(path):
    """Open a plain-text or gzip-compressed BED file for reading."""
    with open(path, "rb") as probe:
        magic = probe.read(2)
    if magic == b"\x1f\x8b":
        return gzip.open(path, "rt", encoding="utf-8")
    return open(path, "rt", encoding="utf-8")


def load_gene_intervals(bed_path):
    """Parse the BED once into {(chrom, name): [min_start, max_end, count]}."""
    intervals = {}
    with open_bed(bed_path) as fh:
        for lineno, raw in enumerate(fh, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            fields = line.split()
            # BED header lines use spaces or tabs ("track name=..." /
            # "track\tname=..."); recognize the first token before shape checks.
            if fields and fields[0] in ("track", "browser"):
                continue
            if len(fields) < 4:
                raise BedFormatError(
                    "{}:{}: expected at least 4 BED columns "
                    "(chrom start end name), got {}".format(
                        bed_path, lineno, len(fields)
                    )
                )
            chrom, start_s, end_s, name = fields[:4]
            try:
                start, end = int(start_s), int(end_s)
            except ValueError:
                raise BedFormatError(
                    "{}:{}: BED coordinates must be integers, got {!r}, {!r}".format(
                        bed_path, lineno, start_s, end_s
                    )
                )
            if start < 0 or end < start:
                raise BedFormatError(
                    "{}:{}: invalid BED interval {}:{}-{}".format(
                        bed_path, lineno, chrom, start, end
                    )
                )
            key = (chrom, name)
            entry = intervals.get(key)
            if entry is None:
                intervals[key] = [start, end, 1]
            else:
                if start < entry[0]:
                    entry[0] = start
                if end > entry[1]:
                    entry[1] = end
                entry[2] += 1
    return intervals


def parse_gene(gene, intervals, base_buffer):
    """Return (chr, start, end, count) of the gene or None if not found."""
    matches = [(key, entry) for key, entry in intervals.items() if key[1] == gene]
    if not matches:
        return None
    chroms = sorted({key[0] for key, _entry in matches})
    if len(chroms) > 1:
        raise BedFormatError(
            "ambiguous gene name {!r} occurs on multiple chromosomes: {}".format(
                gene, ", ".join(chroms)
            )
        )
    chrom = chroms[0]
    _key, entry = matches[0]
    start, end, count = entry
    return chrom, max(0, start - base_buffer), end + base_buffer, count


def parse_region(region):
    match = REGION_RE.match(region)
    if match is None:
        raise BedFormatError("invalid region name: {!r}".format(region))
    chrom, start, end = region.split(":")[0], match.group(1), match.group(2)
    return chrom, int(start), int(end), 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gene-list", required=True)
    ap.add_argument("--genome-bed", required=True)
    ap.add_argument("--base-buffer", type=int, required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--not-found-out", required=True)
    args = ap.parse_args()

    if args.base_buffer < 0:
        print(
            "annotate_genes: error: --base-buffer must be >= 0, got {}".format(
                args.base_buffer
            ),
            file=sys.stderr,
        )
        return 1

    gene_dict = {}
    with open(args.gene_list, newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            gene_dict[row["gene_region"]] = row["ymax"]

    if not gene_dict:
        print(
            "annotate_genes: error: gene list {} contains no entries".format(
                args.gene_list
            ),
            file=sys.stderr,
        )
        return 1

    try:
        intervals = load_gene_intervals(args.genome_bed)
    except (BedFormatError, OSError) as exc:
        print("annotate_genes: error: {}".format(exc), file=sys.stderr)
        return 1

    genes = list(gene_dict.keys())

    # find gtrack parameters for each gene and handle genes not found
    gene_annot_list = []
    remove_genes = []
    try:
        for gene in genes:
            if REGION_RE.match(gene):
                gene_annot_list.append(parse_region(gene) + (gene_dict[gene],))
            else:
                tmp_val = parse_gene(gene, intervals, args.base_buffer)
                if tmp_val is None:
                    remove_genes.append(gene)
                else:
                    gene_annot_list.append(tmp_val + (gene_dict[gene],))
    except BedFormatError as exc:
        print("annotate_genes: error: {}".format(exc), file=sys.stderr)
        return 1

    # save genes not found in the BED; remove a stale list when none are missing
    if remove_genes:
        with open(args.not_found_out, "w", newline="") as f:
            for g in remove_genes:
                f.write(g + "\n")
    elif os.path.exists(args.not_found_out):
        os.remove(args.not_found_out)
    if not gene_annot_list:
        # fail closed: an empty annotation table would silently break
        # downstream plotting/make_bed and hides a typo in the gene list
        print(
            "annotate_genes: error: none of the {} gene list entries were found "
            "in {} (see {})".format(
                len(genes), args.genome_bed, args.not_found_out
            ),
            file=sys.stderr,
        )
        return 1
    genes = [g for g in genes if g not in remove_genes]

    # ':' -> '-' in gene names (output file naming, as upstream)
    genes = [g.replace(":", "-") for g in genes]

    with open(args.out, "w") as f:
        for name, (chrom, start, end, count, ymax) in zip(genes, gene_annot_list):
            f.write(
                "{}\t{}\t{}\t{}\t{}\t{}\n".format(
                    name, chrom, start, end, count, ymax
                )
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
