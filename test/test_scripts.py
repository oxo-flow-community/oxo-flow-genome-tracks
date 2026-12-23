#!/usr/bin/env python3
"""Unit, audit and mutation-sensitivity tests for genome-tracks helper scripts."""
import gzip
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    sys.exit("test/test_scripts.py needs Python 3.11+ (stdlib tomllib) for "
             "its TOML reference checks; the workflow helpers themselves "
             "support Python 3.8+ - see README 'Test'.")
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
ENVS = ROOT / "envs"
PY = sys.executable


def run(cmd, **kwargs):
    return subprocess.run(cmd, capture_output=True, text=True, **kwargs)


class TestAnnotateGenes(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="annotate-genes-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.gene_list = self.tmp / "genes.csv"
        self.gene_list.write_text(
            "gene_region,ymax\nchr1:1000-2000,0\nTmem26,10\nMissing,5\n"
        )
        self.plain_bed = self.tmp / "ref.bed"
        self.plain_bed.write_text(
            "# comment line\n"
            "track name=ref\n"
            "track\tname=tabbed\n"
            "browser position chr1:1-10\n"
            "browser\tposition\tchr1:1-10\n"
            "\n"
            "chr1\t100000\t100500\tTmem26\t0\t+\t100000\t100500\t0\t1\t500,\t0,\n"
            "chr1\t100100\t101000\tTmem26\t0\t+\t100100\t101000\t0\t1\t900,\t0,\n"
            "chr1\t5000\t6000\tOtherGene\t0\t+\t5000\t6000\t0\t1\t1000,\t0,\n"
        )
        self.gz_bed = self.tmp / "ref.bed.gz"
        with open(self.gz_bed, "wb") as raw:
            raw.write(gzip.compress(self.plain_bed.read_bytes()))

    def invoke(self, bed, out_name="out.tsv", gene_list=None, script=None):
        out = self.tmp / out_name
        nf = self.tmp / ("notfound-" + out_name + ".csv")
        script = script or SCRIPTS / "annotate_genes.py"
        proc = run([PY, str(script), "--gene-list", str(gene_list or self.gene_list),
                    "--genome-bed", str(bed), "--base-buffer", "2000",
                    "--out", str(out), "--not-found-out", str(nf)])
        return proc, out, nf

    def test_plain_and_gzip_numeric_annotation(self):
        expected = (
            "chr1-1000-2000\tchr1\t1000\t2000\t1\t0\n"
            "Tmem26\tchr1\t98000\t103000\t2\t10\n"
        )
        p1, out1, nf1 = self.invoke(self.plain_bed, "plain.tsv")
        self.assertEqual(p1.returncode, 0, p1.stderr)
        self.assertEqual(out1.read_text(), expected)
        self.assertEqual(nf1.read_text(), "Missing\n")
        p2, out2, nf2 = self.invoke(self.gz_bed, "gz.tsv")
        self.assertEqual(p2.returncode, 0, p2.stderr)
        self.assertEqual(out2.read_text(), expected)
        self.assertEqual(out2.read_text(), out1.read_text())
        self.assertEqual(nf2.read_text(), "Missing\n")

    def test_fixture_bed_values(self):
        out = self.tmp / "fixture.tsv"
        nf = self.tmp / "fixture-notfound.csv"
        proc = run([PY, str(SCRIPTS / "annotate_genes.py"),
                    "--gene-list", str(ROOT / "test/fixtures/genes.csv"),
                    "--genome-bed", str(ROOT / "test/fixtures/genome_bed/ref.bed.gz"),
                    "--base-buffer", "2000", "--out", str(out),
                    "--not-found-out", str(nf)])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = [line.split("\t") for line in out.read_text().splitlines()]
        self.assertEqual(rows, [
            ["chr1-1000-2000", "chr1", "1000", "2000", "1", "0"],
            ["Tmem26", "chr1", "98000", "103000", "2", "10"],
        ])
        self.assertFalse(nf.exists(), "empty not-found file should not be created")

    def test_generic_contig_regions_are_verbatim(self):
        # chrM / chrUn_* / alternate contigs must be taken as verbatim
        # regions, not misread as gene symbols.
        gene_list = self.tmp / "generic_contigs.csv"
        gene_list.write_text(
            "gene_region,ymax\n"
            "chrM:1-100,0\n"
            "chrUn_gl000220:500-900,7\n"
            "chr1_KI270706v1_random:100-200,0\n"
            "Tmem26,10\n"
            "MissingGene,5\n"
        )
        proc, out, nf = self.invoke(self.plain_bed, "contigs.tsv",
                                    gene_list=gene_list)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out.read_text(), (
            "chrM-1-100\tchrM\t1\t100\t1\t0\n"
            "chrUn_gl000220-500-900\tchrUn_gl000220\t500\t900\t1\t7\n"
            "chr1_KI270706v1_random-100-200\t"
            "chr1_KI270706v1_random\t100\t200\t1\t0\n"
            "Tmem26\tchr1\t98000\t103000\t2\t10\n"
        ))
        self.assertEqual(nf.read_text(), "MissingGene\n")

        # Mutation: restoring the old chr[0-9XY]-only regex misclassifies
        # chrM/chrUn/alt regions as gene symbols (they land in not-found).
        mutated = self.tmp / "mutated_region_re.py"
        src = (SCRIPTS / "annotate_genes.py").read_text()
        self.assertIn(r"^[^:\s]+:([0-9]+)-([0-9]+)$", src)
        mutated.write_text(src.replace(
            r"^[^:\s]+:([0-9]+)-([0-9]+)$",
            r"^chr[0-9XY]+:([0-9]+)-([0-9]+)$"))
        proc_mut, out_mut, nf_mut = self.invoke(
            self.plain_bed, "contigs-mut.tsv", gene_list=gene_list,
            script=mutated)
        self.assertEqual(proc_mut.returncode, 0, proc_mut.stderr)
        mut_rows = out_mut.read_text().splitlines()
        self.assertNotIn("chrM-1-100\tchrM\t1\t100\t1\t0", mut_rows)
        self.assertIn("chrM:1-100", nf_mut.read_text())
        self.assertIn("chrUn_gl000220:500-900", nf_mut.read_text())

    def test_malformed_inputs_fail_with_clear_error(self):
        cases = [
            ("short.bed", "chr1\t1\t2\n", "expected at least 4 BED columns"),
            ("coords.bed", "chr1\tX\t5\tTmem26\n", "must be integers"),
            ("order.bed", "chr1\t10\t5\tTmem26\n", "invalid BED interval"),
        ]
        for name, text, needle in cases:
            bed = self.tmp / name
            bed.write_text(text)
            proc, out, _ = self.invoke(bed, name + ".tsv")
            self.assertNotEqual(proc.returncode, 0, name)
            self.assertIn(needle, proc.stderr, name)
            self.assertIn(name + ":1:", proc.stderr, name)
            self.assertFalse(out.exists(), name)

    def test_gene_near_contig_start_is_clamped_to_zero(self):
        bed = self.tmp / "near_start.bed"
        bed.write_text("chr1\t100\t500\tNearStart\t0\t+\t100\t500\t0\t1\t400,\t0,\n")
        gene_list = self.tmp / "near_genes.csv"
        gene_list.write_text("gene_region,ymax\nNearStart,5\n")
        proc, out, _ = self.invoke(bed, "near.tsv", gene_list=gene_list)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out.read_text(), "NearStart\tchr1\t0\t2500\t1\t5\n")

        # Mutation: dropping the lower clamp reproduces the old negative start.
        mutated = self.tmp / "mutated_clamp.py"
        src = (SCRIPTS / "annotate_genes.py").read_text()
        self.assertIn("max(0, start - base_buffer)", src)
        mutated.write_text(src.replace("max(0, start - base_buffer)",
                                       "start - base_buffer"))
        proc_mut, out_mut, _ = self.invoke(
            bed, "near-mut.tsv", gene_list=gene_list, script=mutated)
        self.assertEqual(proc_mut.returncode, 0, proc_mut.stderr)
        self.assertIn("\t-1900\t", out_mut.read_text())

    def test_duplicate_gene_across_chromosomes_is_rejected(self):
        bed = self.tmp / "dup.bed"
        bed.write_text(
            "chr1\t100\t200\tDup\t0\t+\t100\t200\t0\t1\t100,\t0,\n"
            "chr2\t300\t400\tDup\t0\t+\t300\t400\t0\t1\t100,\t0,\n"
            "chr1\t1000\t1200\tTmem26\t0\t+\t1000\t1200\t0\t1\t200,\t0,\n"
        )
        gene_list = self.tmp / "dup_genes.csv"
        gene_list.write_text("gene_region,ymax\nDup,5\n")
        proc, out, _ = self.invoke(bed, "dup.tsv", gene_list=gene_list)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("ambiguous gene name 'Dup' occurs on multiple chromosomes", proc.stderr)
        self.assertIn("chr1, chr2", proc.stderr)
        self.assertFalse(out.exists())

        # An ambiguous name that is NOT requested must not reject another gene.
        other_list = self.tmp / "other_genes.csv"
        other_list.write_text("gene_region,ymax\nTmem26,3\n")
        proc_ok, out_ok, _ = self.invoke(bed, "dup-other.tsv", gene_list=other_list)
        self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
        self.assertEqual(out_ok.read_text(), "Tmem26\tchr1\t0\t3200\t1\t3\n")

        # Mutation: disabling the cross-chromosome rejection accepts one locus.
        mutated = self.tmp / "mutated_dup.py"
        src = (SCRIPTS / "annotate_genes.py").read_text()
        self.assertIn("if len(chroms) > 1:", src)
        mutated.write_text(src.replace("if len(chroms) > 1:", "if False:"))
        proc_mut, out_mut, _ = self.invoke(
            bed, "dup-mut.tsv", gene_list=gene_list, script=mutated)
        self.assertEqual(proc_mut.returncode, 0, proc_mut.stderr)
        self.assertTrue(out_mut.exists())

    def test_negative_base_buffer_is_rejected(self):
        out = self.tmp / "negbuf.tsv"
        nf = self.tmp / "negbuf-notfound.csv"
        proc = run([PY, str(SCRIPTS / "annotate_genes.py"),
                    "--gene-list", str(self.gene_list),
                    "--genome-bed", str(self.plain_bed),
                    "--base-buffer", "-1", "--out", str(out),
                    "--not-found-out", str(nf)])
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--base-buffer must be >= 0", proc.stderr)
        self.assertFalse(out.exists())

    def test_all_genes_missing_fails_closed(self):
        missing = self.tmp / "missing.csv"
        missing.write_text("gene_region,ymax\nNotInBed,1\n")
        proc, out, nf = self.invoke(self.plain_bed, "missing.tsv", gene_list=missing)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("none of the 1 gene list entries were found", proc.stderr)
        self.assertFalse(out.exists(), "empty annotation output must not be accepted")
        self.assertEqual(nf.read_text(), "NotInBed\n")

    def test_empty_gene_list_fails_closed(self):
        empty = self.tmp / "empty.csv"
        empty.write_text("gene_region,ymax\n")
        proc, out, _ = self.invoke(self.plain_bed, "empty.tsv", gene_list=empty)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("contains no entries", proc.stderr)
        self.assertFalse(out.exists())

    def test_validation_mutation_is_detected(self):
        mutated = self.tmp / "mutated_annotate.py"
        src = (SCRIPTS / "annotate_genes.py").read_text()
        self.assertIn("if len(fields) < 4:", src)
        mutated.write_text(src.replace("if len(fields) < 4:", "if False:"))
        bed = self.tmp / "short2.bed"
        bed.write_text("chr1\t1\t2\n")
        orig_proc, _, _ = self.invoke(bed, "orig.tsv")
        mut_proc, _, _ = self.invoke(bed, "mut.tsv", script=mutated)
        self.assertNotEqual(orig_proc.returncode, 0)
        self.assertIn("expected at least 4 BED columns", orig_proc.stderr)
        self.assertNotIn("expected at least 4 BED columns", mut_proc.stderr)
        self.assertNotEqual(mut_proc.returncode, 0)

    def test_region_pair_contract_and_documented_lookup(self):
        # gene_list uses chr:start-end; annotate writes chr-start-end; plot_tracks
        # looks up pair_id literally in the generated annotation table.
        out = self.tmp / "region-contract.tsv"
        nf = self.tmp / "region-contract-notfound.csv"
        region_list = self.tmp / "region_genes.csv"
        region_list.write_text("gene_region,ymax\nchr1:1000-2000,0\n")
        proc = run([PY, str(SCRIPTS / "annotate_genes.py"),
                    "--gene-list", str(region_list),
                    "--genome-bed", str(self.plain_bed),
                    "--base-buffer", "2000", "--out", str(out),
                    "--not-found-out", str(nf)])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out.read_text(),
                         "chr1-1000-2000\tchr1\t1000\t2000\t1\t0\n")
        self.assertFalse(nf.exists())
        # Same awk lookup as plot_tracks: annotation name matches pair_id.
        found = run(["awk", "-F", "\t", "$1==g", "g=chr1-1000-2000", str(out)])
        self.assertEqual(found.returncode, 0, found.stderr)
        self.assertIn("chr1-1000-2000\tchr1\t1000\t2000\t1\t0", found.stdout)
        # A colon-form pair_id does not match the rewritten annotation name.
        colon = run(["awk", "-F", "\t", "$1==g", "g=chr1:1000-2000", str(out)])
        self.assertEqual(colon.returncode, 0, colon.stderr)
        self.assertEqual(colon.stdout, "")
        # Hyphen-form gene_list input is treated as a gene symbol, not a region.
        bad_list = self.tmp / "hyphen_genes.csv"
        bad_list.write_text("gene_region,ymax\nchr1-1000-2000,0\n")
        bad_out = self.tmp / "hyphen.tsv"
        bad_nf = self.tmp / "hyphen-notfound.csv"
        proc_bad = run([PY, str(SCRIPTS / "annotate_genes.py"),
                        "--gene-list", str(bad_list),
                        "--genome-bed", str(self.plain_bed),
                        "--base-buffer", "2000", "--out", str(bad_out),
                        "--not-found-out", str(bad_nf)])
        self.assertNotEqual(proc_bad.returncode, 0)
        self.assertIn("none of the 1 gene list entries were found", proc_bad.stderr)
        self.assertEqual(bad_nf.read_text(), "chr1-1000-2000\n")
        self.assertFalse(bad_out.exists())

    def test_fixture_pairs_match_generated_annotation_names(self):
        out = self.tmp / "fixture-pairs.tsv"
        nf = self.tmp / "fixture-pairs-notfound.csv"
        proc = run([PY, str(SCRIPTS / "annotate_genes.py"),
                    "--gene-list", str(ROOT / "test/fixtures/genes.csv"),
                    "--genome-bed", str(ROOT / "test/fixtures/genome_bed/ref.bed.gz"),
                    "--base-buffer", "2000", "--out", str(out),
                    "--not-found-out", str(nf)])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        names = [line.split("\t")[0] for line in out.read_text().splitlines()]
        wf = tomllib.loads((ROOT / "main.oxoflow").read_text())
        pairs = [p["pair_id"] for p in wf.get("pairs", [])]
        self.assertEqual(sorted(pairs), sorted(names))
        self.assertIn("chr1-1000-2000", names)
        self.assertIn("Tmem26", names)
        self.assertFalse(nf.exists())


class TestUcscHub(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ucsc-hub-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bw = self.tmp / "bigWigs"
        self.bw.mkdir()
        for g in ("treated", "untreated", "g1"):
            (self.bw / f"{g}.bw").write_bytes(b"bigwig-stub-" + g.encode())

    def invoke(self, groups, colors="untreated=#800080,treated=#00FFFF", script=None):
        return run([PY, str(script or SCRIPTS / "ucsc_hub.py"),
                    "--bw-dir", str(self.bw), "--genome", "mm10",
                    "--project-name", "myData", "--email", "e@x",
                    "--groups", groups, "--colors", colors])

    def test_hub_content_numeric_colors_and_missing_group_skip(self):
        gdir = self.bw / "mm10"
        gdir.mkdir()
        proc = self.invoke("g1,missing,chr1-1000-2000,treated,untreated")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        links = {p.name for p in gdir.iterdir() if p.is_symlink()}
        self.assertEqual(links, {"g1.bw", "treated.bw", "untreated.bw"})
        self.assertEqual(os.readlink(gdir / "treated.bw"), "../treated.bw")
        self.assertEqual((self.bw / "genomes.txt").read_text(),
                         "genome mm10\ntrackDb mm10/trackDb.txt\n")
        self.assertEqual((self.bw / "hub.txt").read_text(),
                         "hub myData\nshortLabel myData\nlongLabel myData\n"
                         "genomesFile genomes.txt\nemail e@x\n")
        tdb = (gdir / "trackDb.txt").read_text()
        self.assertNotIn("track missing", tdb)
        self.assertNotIn("track chr1-1000-2000", tdb)
        for group in ("g1", "treated", "untreated"):
            self.assertIn(f"track {group}\n", tdb)
        colors = dict(
            (m.group(1), m.group(2))
            for m in re.finditer(
                r"^track (\S+)\n(?:(?!^track ).*\n)*?color ([0-9,]+)", tdb, re.M)
        )
        self.assertEqual(colors, {
            "g1": "0,0,0",
            "treated": "0,255,255",
            "untreated": "128,0,128",
        })
        self.assertEqual(len(re.findall(r"^track \S+$", tdb, re.M)), 4)

    def test_rerun_removes_stale_symlinks_for_removed_groups(self):
        gdir = self.bw / "mm10"
        gdir.mkdir()
        (gdir / "ghost.bw").symlink_to("../ghost.bw")
        (gdir / "oldgroup.bw").symlink_to("../oldgroup.bw")
        # fake stale link for a group present on disk but not in --groups
        proc = self.invoke("treated,untreated")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse((gdir / "ghost.bw").exists())
        self.assertFalse((gdir / "oldgroup.bw").is_symlink())
        self.assertFalse((gdir / "g1.bw").is_symlink())
        self.assertEqual((gdir / "treated.bw").resolve(), (self.bw / "treated.bw").resolve())
        tdb = (gdir / "trackDb.txt").read_text()
        self.assertNotIn("track g1", tdb)
        self.assertNotIn("track ghost", tdb)

    def test_stale_cleanup_mutation_is_detected(self):
        gdir = self.bw / "mm10"
        gdir.mkdir()
        mutated = self.tmp / "mutated_ucsc_hub.py"
        src = (SCRIPTS / "ucsc_hub.py").read_text()
        needle = "for name in sorted(os.listdir(genome_dir)):"
        self.assertIn(needle, src)
        mutated.write_text(src.replace(needle, "for name in []:"))
        (gdir / "ghost.bw").symlink_to("../ghost.bw")
        p_mut = self.invoke("treated,untreated", script=mutated)
        self.assertEqual(p_mut.returncode, 0, p_mut.stderr)
        self.assertTrue((gdir / "ghost.bw").is_symlink(),
                        "mutated script should leave the stale link")
        (gdir / "ghost.bw").unlink()
        p_orig = self.invoke("treated,untreated")
        self.assertEqual(p_orig.returncode, 0, p_orig.stderr)
        self.assertFalse((gdir / "ghost.bw").is_symlink())

    def test_empty_groups_fails_closed(self):
        proc = self.invoke("")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--groups is empty", proc.stderr)


class TestExportConfig(unittest.TestCase):
    def test_export_matches_config_table(self):
        with tempfile.TemporaryDirectory(prefix="export-config-") as tmp:
            out = Path(tmp) / "config.json"
            proc = run([PY, str(SCRIPTS / "export_config.py"),
                        str(ROOT / "main.oxoflow"), str(out)])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            exported = json.loads(out.read_text())
            with open(ROOT / "main.oxoflow", "rb") as fh:
                declared = tomllib.load(fh)["config"]
            self.assertEqual(exported, declared)
            self.assertEqual(exported["width"], "20")
            self.assertEqual(exported["base_buffer"], "2000")
            self.assertIs(exported["sc_enabled"], True)
            self.assertIs(exported["plot_enabled"], False)
            self.assertEqual(exported["sc_groups"], "g1,g2")
            self.assertNotIn("samples_list", exported)
            self.assertNotIn("samples_cohort", exported)

    def test_bad_usage_returns_nonzero(self):
        proc = run([PY, str(SCRIPTS / "export_config.py")])
        self.assertEqual(proc.returncode, 1)
        self.assertIn("usage:", proc.stderr)

    def _load_module(self):
        spec = importlib.util.spec_from_file_location(
            "export_config_under_test", SCRIPTS / "export_config.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_fallback_parser_matches_tomllib_on_workflow(self):
        mod = self._load_module()
        text = (ROOT / "main.oxoflow").read_text()
        self.assertEqual(mod.parse_config_fallback(text),
                         tomllib.loads(text)["config"])

    def test_fallback_parser_handles_toml_subset_and_rejects_garbage(self):
        mod = self._load_module()
        sample = (
            "[defaults]\n"
            "time_limit = \"24h\"  # ignored table\n"
            "\n"
            "[config] # the exported table\n"
            "plain = \"hello # not a comment\" # real comment\n"
            'escaped = "tab\\tquote\\\"end"\n'
            "literal = 'single # raw'\n"
            "enabled = true\n"
            "disabled = false\n"
            "count = 42\n"
            "ratio = 0.25\n"
            "items = [\n"
            "  \"a\",  # first\n"
            "  \"b\",\n"
            "  [1, 2],\n"
            "]\n"
            "[config.nested]\n"
            "not_config = 1\n"
            "[[values]]\n"
            "name = \"sc\"\n"
        )
        expected = tomllib.loads(sample)["config"]
        self.assertEqual(mod.parse_config_fallback(sample), expected)
        self.assertEqual(expected["plain"], "hello # not a comment")
        self.assertEqual(expected["items"], ["a", "b", [1, 2]])
        self.assertEqual(mod.parse_config_fallback(
            "[config]\nkey = [\"x\",]\n"), {"key": ["x"]})
        with self.assertRaises(ValueError):
            mod.parse_config_fallback("[config]\nbad = @nope\n")
        with self.assertRaises(ValueError):
            mod.parse_config_fallback("[config]\nkey = \"unterminated\n")
        with self.assertRaises(ValueError):
            mod.parse_config_fallback("[config]\nkey = [1, 2\n")

    def test_runs_without_tomllib_like_python_310_system(self):
        with tempfile.TemporaryDirectory(prefix="export-no-tomllib-") as tmp:
            # Shadow the stdlib tomllib (Python 3.11+) with a module that
            # raises exactly like Python 3.8/3.10: the script must fall back
            # to its embedded stdlib parser and produce identical JSON.
            shim = Path(tmp) / "tomllib.py"
            shim.write_text("raise ModuleNotFoundError(\"No module named 'tomllib'\")\n")
            out = Path(tmp) / "config.json"
            env = dict(os.environ)
            env["PYTHONPATH"] = tmp + os.pathsep + env.get("PYTHONPATH", "")
            proc = subprocess.run(
                [PY, str(SCRIPTS / "export_config.py"),
                 str(ROOT / "main.oxoflow"), str(out)],
                capture_output=True, text=True, env=env)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            expected = tomllib.loads((ROOT / "main.oxoflow").read_text())["config"]
            self.assertEqual(json.loads(out.read_text()), expected)
            self.assertEqual(expected["project_name"], "myData")
            # Fallback path also handles constructs the old reader used to
            # drop/corrupt and fails closed on invalid TOML.
            cases = [
                ("aot", '[[config.items]]\nname = "x"\n',
                 {"items": [{"name": "x"}]}),
                ("quoted_header", '["config"]\na = 1\n', {"a": 1}),
                ("quoted_dotted", '[config."sub.key"]\na = 1\n',
                 {"sub.key": {"a": 1}}),
                ("inline", '[config]\na = { x = 1, y = "z" }\n',
                 {"a": {"x": 1, "y": "z"}}),
                ("multiline", '[config]\na = """\nhello\nworld"""\n',
                 {"a": "hello\nworld"}),
                ("crlf", "[config]\r\na = 1\r\nb = [2,\r\n3]\r\n",
                 {"a": 1, "b": [2, 3]}),
            ]
            for name, text, want in cases:
                wf = Path(tmp) / (name + ".oxoflow")
                wf.write_bytes(text.encode("utf-8"))
                case_out = Path(tmp) / (name + ".json")
                proc = subprocess.run(
                    [PY, str(SCRIPTS / "export_config.py"),
                     str(wf), str(case_out)],
                    capture_output=True, text=True, env=env)
                self.assertEqual(proc.returncode, 0,
                                 "{}: {}".format(name, proc.stderr))
                self.assertEqual(json.loads(case_out.read_text()), want, name)
            for name, text in (
                    ("dup", "[config]\na = 1\na = 2\n"),
                    ("underscore", "[config]\na = 1__0\n"),
                    ("cr_lines", "[config]\na = 1\rb = 2\r"),
                    ("cr_comment", "[config]\na = 1 # c\rb = 2\r"),
                    ("cr_multiline", "a = '''x\ry'''\n")):
                wf = Path(tmp) / (name + ".oxoflow")
                wf.write_bytes(text.encode("utf-8"))
                case_out = Path(tmp) / (name + ".json")
                proc = subprocess.run(
                    [PY, str(SCRIPTS / "export_config.py"),
                     str(wf), str(case_out)],
                    capture_output=True, text=True, env=env)
                self.assertNotEqual(proc.returncode, 0, name)
                self.assertIn("invalid TOML", proc.stderr, name)
                self.assertFalse(case_out.exists(), name)

    def test_helper_scripts_are_python38_syntax_and_tomllib_guarded(self):
        import ast
        for name in ("export_config.py", "annotate_genes.py", "ucsc_hub.py"):
            src = (SCRIPTS / name).read_text()
            ast.parse(src, feature_version=(3, 8))
        src = (SCRIPTS / "export_config.py").read_text()
        tree = ast.parse(src)

        def imports_tomllib(node):
            if isinstance(node, ast.Import):
                return any(a.name == "tomllib" or a.name.startswith("tomllib.")
                           for a in node.names)
            if isinstance(node, ast.ImportFrom):
                return (node.module == "tomllib"
                        or (node.module or "").startswith("tomllib."))
            return False

        top_imports = [n for n in tree.body if imports_tomllib(n)]
        self.assertEqual(top_imports, [],
                         "tomllib must not be imported outside the fallback guard")
        guarded = False
        for node in tree.body:
            if not isinstance(node, ast.Try):
                continue
            imports = any(imports_tomllib(x) for x in node.body)
            catches = any(
                h.type is not None and isinstance(h.type, ast.Name)
                and h.type.id == "ModuleNotFoundError"
                for h in node.handlers)
            if imports and catches:
                guarded = True
        self.assertTrue(guarded, "export_config must guard tomllib with "
                                 "try/except ModuleNotFoundError")
        # Mutation: an unguarded top-level ``from tomllib import loads`` is
        # detected by the same AST check.
        bad_tree = ast.parse("from tomllib import loads\n")
        self.assertTrue(any(imports_tomllib(n) for n in bad_tree.body))


def parse_env_spec(path):
    """Return (conda deps, pip deps) from the simple env YAML files."""
    conda, pip = [], []
    in_deps = False
    pip_indent = None
    for raw in path.read_text().splitlines():
        stripped = raw.strip()
        indent = len(raw) - len(raw.lstrip())
        if stripped == "dependencies:":
            in_deps = True
            continue
        if not in_deps or not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- "):
            item = stripped[2:].strip()
            if item == "pip:":
                pip_indent = indent
                continue
            if pip_indent is not None and indent > pip_indent:
                pip.append(item)
            else:
                pip_indent = None
                conda.append(item)
    return conda, pip


class TestEnvPinsAndStaticSweep(unittest.TestCase):
    def test_every_env_dependency_is_exactly_pinned(self):
        expected = {
            "pygenometracks.yaml": {
                "samtools": "1.19.2", "deeptools": "3.5.5", "pygenometracks": "3.8",
                "python": "3.10.13", "pip": "24.0", "seaborn": "0.12.2",
                "pybedtools": "0.10.0", "gff2bed": "1.0.3",
                "pytest": "8.3.5",
            },
            "sinto.yaml": {
                "sinto": "0.10.0", "setuptools": "80.9.0",
                "samtools": "1.18", "python": "3.10.8",
            },
            "igv_reports.yaml": {
                "igv-reports": "1.14.1", "python": "3.8.19", "pysam": "0.22.0",
            },
        }
        for name, want in expected.items():
            path = ENVS / name
            self.assertTrue(path.is_file(), name)
            conda, pip = parse_env_spec(path)
            pins = {}
            for dep in conda:
                m = re.fullmatch(r"([A-Za-z0-9_.-]+)=([0-9][A-Za-z0-9._-]*)", dep)
                self.assertIsNotNone(m, f"{name}: unpinned conda dep {dep!r}")
                pins[m.group(1)] = m.group(2)
            self.assertEqual(pins, want, name)
            if pip:
                self.assertEqual(pip[0], "--require-hashes", name)
                self.assertEqual(len(pip), 2, name)
                self.assertTrue(pip[1].startswith("gtracks==1.12.6 "), name)
            else:
                self.assertEqual(pip, [], name)

    def test_pip_lock_closure_and_hashes(self):
        spec = importlib.util.spec_from_file_location(
            "check_env_solve", ROOT / "test" / "check_env_solve.py")
        check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check)
        path = ENVS / "pygenometracks.yaml"
        channels, conda, pip = check.parse_env_spec(path)
        info = check.audit_pip_closure(path, conda, pip)
        self.assertEqual(list(info["requirements"]), ["gtracks"])
        gtracks = info["requirements"]["gtracks"]
        self.assertEqual(gtracks["version"], "1.12.6")
        self.assertEqual(gtracks["hashes"], [
            "sha256:2adc873c91bdd2933dcd6c528858e0ccc51edf1ca1c952c6a86d131e56adff04",
            "sha256:bf590a1eecea539f56a0c7f7f9e8852214d3f19113214f9126b77f08190c376c",
        ])
        self.assertEqual(info["requires_dist"], [
            "deeptools", "gff2bed", "pybedtools", "pygenometracks", "pytest",
            "seaborn",
        ])
        proc = run([PY, str(ROOT / "test" / "check_env_solve.py"), "--offline"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("PIP LOCK OK", proc.stdout)
        self.assertIn("PASS (offline)", proc.stdout)

    def test_pip_lock_mutations_are_rejected(self):
        spec = importlib.util.spec_from_file_location(
            "check_env_solve_mut", ROOT / "test" / "check_env_solve.py")
        check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check)
        with tempfile.TemporaryDirectory(prefix="pip-lock-") as tmp:
            tmp = Path(tmp)
            base_env = (ENVS / "pygenometracks.yaml").read_text()
            base_lock = (ENVS / "pygenometracks-pip-lock.txt").read_text()
            cases = [
                ("missing-require-hashes", base_env.replace("    - --require-hashes\n", ""),
                 base_lock, "lacks --require-hashes"),
                ("missing-require-hashes-lock", base_env,
                 base_lock.replace("\n--require-hashes\n", "\n", 1),
                 "lock file lacks --require-hashes"),
                ("missing-conda-dep", base_env.replace("  - seaborn=0.12.2\n", ""),
                 base_lock, "Requires-Dist not supplied"),
                ("missing-pytest", base_env.replace("  - pytest=8.3.5\n", ""),
                 base_lock, "Requires-Dist not supplied"),
                ("missing-hash", base_env,
                 base_lock.replace(
                     " --hash=sha256:2adc873c91bdd2933dcd6c528858e0ccc51edf1ca1c952c6a86d131e56adff04",
                     ""), "differ from"),
                ("unpinned-lock", base_env,
                 base_lock.replace("gtracks==1.12.6", "gtracks"),
                 "exact name==version"),
            ]
            for name, env_text, lock_text, needle in cases:
                env_path = tmp / f"{name}.yaml"
                lock_path = tmp / f"{name}-pip-lock.txt"
                env_path.write_text(env_text)
                lock_path.write_text(lock_text)
                _, conda, pip = check.parse_env_spec(env_path)
                with self.assertRaises(ValueError) as ctx:
                    check.audit_pip_closure(env_path, conda, pip)
                self.assertIn(needle, str(ctx.exception), name)

    def test_unpinned_dependency_mutation_is_rejected(self):
        pin_re = r"([A-Za-z0-9_.-]+)=([0-9][A-Za-z0-9._-]*)"
        src = (ENVS / "sinto.yaml").read_text()
        mutated = src.replace("samtools=1.18", "samtools").replace(
            "setuptools=80.9.0", "setuptools <81")
        tmp = Path(tempfile.mkdtemp(prefix="env-pin-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        path = tmp / "sinto.yaml"
        path.write_text(mutated)
        bad = [d for d in parse_env_spec(path)[0] if not re.fullmatch(pin_re, d)]
        self.assertEqual(sorted(bad), ["samtools", "setuptools <81"])
        good = [d for d in parse_env_spec(ENVS / "sinto.yaml")[0]
                if not re.fullmatch(pin_re, d)]
        self.assertEqual(good, [])

    def test_metadata_reports_versions_and_honest_scope(self):
        meta = json.loads((ROOT / "metadata.json").read_text())
        reqs = " ".join(meta["installation"]["requirements"])
        for needle in ("samtools 1.19.2", "sinto 0.10.0", "setuptools 80.9.0",
                       "samtools 1.18", "python 3.10.8", "python 3.10.13",
                       "python 3.8.19", "seaborn 0.12.2", "pybedtools 0.10.0",
                       "gff2bed 1.0.3", "gtracks 1.12.6", "--require-hashes"):
            self.assertIn(needle, reqs)
        self.assertIn("0.36.1", meta["installation"]["engine"])
        # Ports declare the UPSTREAM workflow engine (workflow-repo-spec:
        # nextflow|snakemake for ports; oxo-flow is only for originals).
        # The oxo-flow runtime requirement lives in installation.engine.
        self.assertEqual(meta.get("origin"), "port")
        self.assertEqual(meta.get("engine"), "snakemake")
        self.assertEqual(meta.get("source", {}).get("repo"),
                         "epigen/genome_tracks")
        self.assertNotEqual(meta.get("rating"), "live-verified")
        verification = meta.get("verification")
        self.assertIsInstance(verification, dict)
        self.assertTrue(verification.get("summary", "").strip())
        not_live = " ".join(verification.get("not_live_verified", []))
        self.assertIn("igv_report", not_live)
        self.assertIn("two-stage", not_live)
        self.assertIn("env_export", not_live)
        solves = verification.get("env_solve_check", {})
        self.assertIn("pip-lock", solves.get("method", ""))
        self.assertIn("linux-64", solves.get("method", ""))
        for env_name in ("igv_reports.yaml", "pygenometracks.yaml", "sinto.yaml"):
            self.assertIn("packages", solves.get(env_name, ""), env_name)

    def test_ci_pins_engine_asset_and_checksum(self):
        ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
        url = ("https://github.com/Traitome/oxo-flow/releases/download/"
               "v0.36.1/oxo-flow-v0.36.1-x86_64-unknown-linux-gnu.tar.gz")
        digest = "bd5bd067a211aea105c5c8ddb33ab4e17fa243f7a1b9669b13aed504775b158f"

        def pinned(text):
            return (url in text
                    and digest + '  oxo-flow.tar.gz" | sha256sum -c -' in text
                    and "releases/latest" not in text
                    and "oxo-flow-latest" not in text)

        self.assertTrue(pinned(ci))
        # Mutation: the former floating URL + unverified download fails.
        floating = ("https://github.com/Traitome/oxo-flow/releases/latest/download/"
                    "oxo-flow-latest-x86_64-unknown-linux-gnu.tar.gz")
        mutant = ci.replace(url, floating).replace(
            '          echo "' + digest + '  oxo-flow.tar.gz" | sha256sum -c -\n', "")
        self.assertFalse(pinned(mutant))
        self.assertIn("releases/latest", mutant)
        # Engine-scoped: the mutant must have lost the engine pin's checksum
        # verification. (Other steps may checksum their own downloads, e.g.
        # the pinned Miniforge installer; the guard is about the engine asset.)
        self.assertNotIn(digest, mutant)
        self.assertNotIn('oxo-flow.tar.gz" | sha256sum -c -', mutant)

    def test_sc_and_bulk_group_names_are_disjoint_and_guarded(self):
        wf = tomllib.loads((ROOT / "main.oxoflow").read_text())
        bulk = [s for g in wf["sample_groups"] for s in g["samples"]]
        sc_values = [v for entry in wf["values"]
                     if entry["name"] == "sc_group" for v in entry["values"]]
        sc_cfg = [s for s in wf["config"]["sc_groups"].split(",") if s]
        self.assertEqual(sorted(sc_cfg), sorted(sc_values))
        pairs = [p["pair_id"] for p in wf.get("pairs", [])]
        self.assertFalse(set(bulk) & set(sc_cfg),
                         "bulk/sc group names overlap: {} vs {}".format(bulk, sc_cfg))
        self.assertFalse(set(bulk) & set(sc_values))
        self.assertFalse(set(pairs) & set(sc_cfg),
                         "pair/sc group names overlap: {} vs {}".format(
                             pairs, sc_cfg))
        self.assertFalse(set(pairs) & set(sc_values))
        # Guard-check all bulk samples across EVERY [[sample_groups]] entry
        # from the explicit workflow declarations, failing closed on
        # pair_id/bulk collisions and duplicate identifiers.
        self.assertEqual(wf["config"].get("pairs_list"), "",
                         "pairs_list template default missing")
        rules = {r["name"]: r for r in wf["rules"]}
        validation = rules["validate_bulk_samples"]
        self.assertIn("main.oxoflow", validation.get("input", []))
        self.assertIn("scripts/export_config.py", validation.get("input", []))
        self.assertIn(
            "python3 scripts/export_config.py --sc-group-names main.oxoflow",
            validation["shell"])
        self.assertIn("is a configured pair ID", validation["shell"])
        self.assertIn("collides with a single-cell group", validation["shell"])
        self.assertIn("runtime samples_list/pairs_list overlap", validation["shell"])
        self.assertLess(validation["shell"].index("is a configured pair ID"),
                        validation["shell"].index("mkdir -p"),
                        "validation pair guard must precede marker creation")
        for name in ("merge_bams", "coverage"):
            shell = rules[name]["shell"]
            self.assertIn("validate_bulk_samples",
                          rules[name].get("depends_on", []), name)
            self.assertIn("main.oxoflow", rules[name].get("input", []), name)
            self.assertIn("scripts/export_config.py",
                          rules[name].get("input", []), name)
            self.assertIn(
                "python3 scripts/export_config.py --sc-group-names "
                "main.oxoflow", shell, name)
            self.assertIn("collides with a single-cell group", shell, name)
            self.assertIn("is a configured pair ID", shell, name)
            self.assertIn('{config.sc_enabled}', shell, name)
            self.assertLess(shell.index("is a configured pair ID"),
                            shell.index('rm -f "$out"'),
                            name + ": pair guard must precede stale-output removal")
            self.assertLess(shell.index("collides with a single-cell group"),
                            shell.index('rm -f "$out"'),
                            name + ": bulk guard must precede stale-output removal")
        for name in ("merge_sc_bams", "coverage_sc"):
            shell = rules[name]["shell"]
            self.assertIn("main.oxoflow", rules[name].get("input", []), name)
            self.assertIn("scripts/export_config.py",
                          rules[name].get("input", []), name)
            self.assertIn(
                'python3 scripts/export_config.py --runtime-bulk-samples '
                'main.oxoflow "$all_samples" "$pair_ids"', shell, name)
            self.assertIn(
                "[ -f main.oxoflow ] && [ -f scripts/export_config.py ]",
                shell, name)
            self.assertIn('all_samples="{config.samples_list}"', shell, name)
            self.assertIn('pair_ids="{config.pairs_list}"', shell, name)
            self.assertIn('{config.samples_cohort}', shell, name)
            self.assertIn("*\",{sc_group},\"*", shell, name)
            self.assertIn("collides with a bulk group", shell, name)
            self.assertIn("pair_id $_p collides with a bulk sample name",
                          shell, name)
            self.assertIn(
                "runtime samples_list/pairs_list overlap", shell, name)
            self.assertIn('bulk_groups="${bulk_groups:+$bulk_groups,}$_name"',
                          shell, name)
            self.assertIn("validate_bulk_samples",
                          rules[name].get("depends_on", []), name)
            self.assertIn("is a configured pair ID", shell, name)
            self.assertIn("_sorted_union", shell, name)
            self.assertLess(shell.index("is a configured pair ID"),
                            shell.index('rm -f "$out"'),
                            name + ": sc pair-ID guard must run before stale-output removal")
            self.assertLess(shell.index("collides with a bulk group"),
                            shell.index('rm -f "$out"'),
                            name + ": collision guard must run before stale-output removal")
            # Mutation: reverting to the old static-only helper (ignoring
            # runtime samples_list/pairs_list) is detected.
            fragile = shell.replace(
                'python3 scripts/export_config.py --runtime-bulk-samples '
                'main.oxoflow "$all_samples" "$pair_ids"',
                "python3 scripts/export_config.py --bulk-samples main.oxoflow")
            self.assertNotIn(
                'python3 scripts/export_config.py --runtime-bulk-samples '
                'main.oxoflow "$all_samples" "$pair_ids"', fragile, name)

    def test_readme_does_not_claim_bulk_coverage_collision_guard(self):
        readme = (ROOT / "README.md").read_text()
        old_claim = "and bulk/sc collision guard as bulk `coverage`"
        old_none = "bulk `coverage` itself has no collision guard"
        self.assertNotIn(old_claim, readme)
        self.assertNotIn(old_none, readme)
        self.assertIn(
            "both bulk and sc sides guard before deletion, with runtime "
            "`--samples` reconciliation", readme)
        self.assertIn("--runtime-bulk-samples", readme)
        self.assertIn("--sc-group-names", readme)
        # Mutation: restoring the old false wording fails the check.
        restored = readme.replace(
            "both bulk and sc sides guard before deletion",
            "bulk `coverage` itself has no collision guard")
        self.assertIn(old_none, restored)

    def test_bamcoverage_uses_rule_threads_not_max(self):
        wf = tomllib.loads((ROOT / "main.oxoflow").read_text())
        params = wf["config"]["bamCoverage_parameters"]
        self.assertNotIn("-p", params.split())
        self.assertNotIn("max", params.split())
        rules = {r["name"]: r for r in wf["rules"]}
        for name in ("coverage", "coverage_sc"):
            shell = rules[name]["shell"]
            self.assertIn("{config.bamCoverage_parameters} -p {threads}", shell, name)
            self.assertEqual(rules[name]["resources"]["threads"], 4, name)
        readme = (ROOT / "README.md").read_text()
        self.assertIn("-p {threads}", readme)
        self.assertIn("tomllib", readme)

    def test_sc_samples_config_matches_values_list(self):
        wf = tomllib.loads((ROOT / "main.oxoflow").read_text())
        sc_samples = [v["values"] for v in wf["values"] if v["name"] == "sc_sample"]
        sc_groups = [v["values"] for v in wf["values"] if v["name"] == "sc_group"]
        self.assertEqual(len(sc_samples), 1)
        self.assertEqual(len(sc_groups), 1)
        self.assertEqual(wf["config"]["sc_samples"].split(","), sc_samples[0])
        self.assertEqual(wf["config"]["sc_groups"].split(","), sc_groups[0])
        merge = next(r for r in wf["rules"] if r["name"] == "merge_sc_bams")
        self.assertEqual(merge.get("input", []),
                         ["main.oxoflow", "scripts/export_config.py"])
        self.assertIn("config.sc_samples", merge["shell"])

    def test_no_container_directives_and_expected_envs(self):
        text = (ROOT / "main.oxoflow").read_text()
        self.assertIsNone(re.search(r"^\s*(docker|singularity|apptainer|container)\s*=",
                                   text, re.M))
        self.assertNotIn("docker://", text)
        self.assertNotIn("singularity://", text)
        wf = tomllib.loads(text)
        rules = {r["name"]: r for r in wf["rules"]}
        expected_env = {
            "merge_bams": "pygenometracks.yaml",
            "coverage": "pygenometracks.yaml",
            "plot_tracks": "pygenometracks.yaml",
            "split_sc_bam_sinto": "sinto.yaml",
            "split_sc_bam": "sinto.yaml",
            "merge_sc_bams": "pygenometracks.yaml",
            "coverage_sc": "pygenometracks.yaml",
            "igv_report": "igv_reports.yaml",
            "env_export_pygenometracks": "pygenometracks.yaml",
            "env_export_sinto": "sinto.yaml",
            "env_export_igv_reports": "igv_reports.yaml",
        }
        for rule, env in expected_env.items():
            self.assertEqual(rules[rule]["environment"]["conda"], f"envs/{env}", rule)
            self.assertTrue((ROOT / "envs" / env).is_file(), env)
        for name, rule in rules.items():
            for entry in rule.get("expand_inputs", []):
                for var, ref in entry.get("variables", {}).items():
                    self.assertNotEqual(ref, "config.samples_list",
                                        f"{name} expands over derived samples_list")
        for name in ("plot_tracks", "ucsc_hub", "igv_report"):
            refs = [v for e in rules[name]["expand_inputs"]
                    for v in e["variables"].values()]
            self.assertIn("config.samples_cohort", refs, name)
            self.assertIn("config.sc_groups", refs, name)
        self.assertIn({"pair_id": "Tmem26", "experiment": "Tmem26"}, wf["pairs"])
        self.assertIn({"pair_id": "chr1-1000-2000", "experiment": "chr1-1000-2000"},
                      wf["pairs"])


class TestDocumentedContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.readme = (ROOT / "README.md").read_text()
        cls.readme_flat = " ".join(cls.readme.split())
        cls.runtime_flat = " ".join(
            (ROOT / "docs" / "runtime-samples.md").read_text().split())
        cls.fidelity_flat = " ".join(
            (ROOT / "docs" / "fidelity.md").read_text().split())
        cls.script_linking_flat = " ".join(
            (ROOT / "docs" / "script-linking.md").read_text().split())
        cls.verification_flat = " ".join(
            (ROOT / "docs" / "verification.md").read_text().split())
        cls.workflow_text = (ROOT / "main.oxoflow").read_text()
        cls.workflow_flat = " ".join(cls.workflow_text.split())
        cls.wf = tomllib.loads(cls.workflow_text)

    def test_region_pair_contract_guards_docs(self):
        self.assertNotIn("gene_region` values must match the `[[pairs]]` `pair_id`s",
                         self.readme_flat)
        self.assertNotIn("pair IDs must exist in `gene_list` and the genome BED",
                         self.readme_flat)
        self.assertNotIn("pair_id` must appear in `gene_list`", self.runtime_flat)
        self.assertIn("`:` replaced by `-`", self.readme_flat)
        self.assertIn("`chr1:1000-2000`", self.readme_flat)
        self.assertIn("`chr1-1000-2000`", self.readme_flat)
        self.assertIn("chr1-1000-2000", self.runtime_flat)
        self.assertNotIn("pair_id must appear in gene_list", self.workflow_flat)

    def test_no_sc_documented_path_keeps_values_declarations(self):
        self.assertNotIn("remove/ignore the sc `[[values]]`", self.readme_flat)
        self.assertNotIn("ensure no `[[values]]`", self.readme_flat)
        self.assertIn("leave the `[[values]]` `sc_sample`/`sc_group` blocks in place",
                      self.readme_flat)
        self.assertIn("keep the `[[values]]`", self.runtime_flat)
        rules = {r["name"]: r for r in self.wf["rules"]}
        for name in ("split_sc_bam_sinto", "split_sc_bam", "merge_sc_bams", "coverage_sc"):
            self.assertEqual(rules[name].get("when"), "config.sc_enabled", name)

    def test_config_export_docs_static_defaults(self):
        self.assertNotIn("runtime-effective config (incl. CLI overrides)", self.readme_flat)
        self.assertNotIn("for the runtime parameters", self.readme_flat)
        self.assertIn("JSON dump of the workflow file's static `[config]` table",
                      self.readme_flat)
        self.assertIn("CLI `--arg`/positional overrides are not written into it",
                      self.readme_flat)
        self.assertIn("dumps the workflow file's static `[config]` table as JSON",
                      self.fidelity_flat)

    def test_genes_not_found_and_hub_access_docs(self):
        self.assertIn(
            "`genes_not_found.csv` is written only when requested gene symbols are "
            "missing from `genome_bed`", self.readme_flat)
        tree_line = next(line for line in self.readme.splitlines()
                         if line.startswith("├── genes_not_found.csv"))
        self.assertIn("CONDITIONAL", tree_line)
        self.assertIn("absent when all resolve", tree_line)
        self.assertIn("it lists only missing gene symbols, never regions", self.readme_flat)
        self.assertIn("serve `results/genome_tracks/bigWigs/` over HTTP(S)",
                      self.readme_flat)
        self.assertNotIn("point the browser at that file", self.readme_flat)

    def test_compute_resource_summary_matches_workflow(self):
        rules = {r["name"]: r for r in self.wf["rules"]}
        groups = {}
        for name, rule in rules.items():
            res = rule.get("resources", {})
            groups.setdefault((res.get("threads"), res.get("memory")), []).append(name)
        expected = {
            (4, "4000M"): {"merge_bams", "coverage", "split_sc_bam_sinto",
                           "merge_sc_bams", "coverage_sc"},
            (1, "4000M"): {"annotate_genes", "plot_tracks",
                           "env_export_pygenometracks", "env_export_sinto",
                           "env_export_igv_reports"},
            (1, "1000M"): {"validate_bulk_samples", "ucsc_hub", "annot_export",
                           "gene_list_export", "config_export", "split_sc_bam",
                           "make_bed"},
            (1, "8000M"): {"igv_report"},
        }
        self.assertEqual({k: set(v) for k, v in groups.items()}, expected)
        self.assertNotIn("`split_sc_bam` and helper rules use 1 CPU / 1000 MB",
                         self.readme_flat)
        self.assertIn(
            "`annotate_genes`, `plot_tracks` and the `env_export_*` rules use 1 CPU / "
            "4000 MB", self.readme_flat)
        self.assertIn("`make_bed`) use 1 CPU / 1000 MB", self.readme_flat)
        meta = json.loads((ROOT / "metadata.json").read_text())
        reqs = " ".join(meta["installation"]["requirements"])
        self.assertIn(
            "annotate_genes, plot_tracks and env_export_pygenometracks/sinto/"
            "igv_reports 1 CPU / 4000 MB", reqs)
        self.assertNotIn(
            "helper rules and the per-group split_sc_bam publisher need 1 CPU / 1 GB",
            reqs)

    def test_extra_sample_groups_warning_and_docs(self):
        self.assertIn("expand over **every** `[[sample_groups]]` entry", self.readme_flat)
        self.assertIn("get merged BAMs and coverage bigWigs only", self.readme_flat)
        self.assertIn("omitted from the hub and plots", self.readme_flat)
        self.assertIn("derived from the `cohort` `[[sample_groups]]` entry",
                      self.readme_flat)
        self.assertNotIn("keep `config.samples_cohort`/`sc_groups` inputs in sync",
                         self.readme_flat)
        self.assertIn("per `[[sample_groups]]` entry", self.fidelity_flat)
        self.assertNotIn("per annotation group", self.fidelity_flat)

    def test_samples_cohort_override_warning_and_derived_default(self):
        self.assertNotIn("not a user-editable key", self.readme_flat)
        self.assertIn("derived from the `cohort` `[[sample_groups]]` entry",
                      self.readme_flat)
        self.assertIn(
            "do not set or override `samples_cohort` in `[config]` or on the "
            "command line", self.readme_flat)
        self.assertIn("silently desynchronizing", self.readme_flat)
        self.assertIn("Do not set or override `samples_cohort`",
                      self.runtime_flat)
        self.assertIn("silently desynchronizing", self.runtime_flat)
        self.assertIn("do not override it", self.fidelity_flat)
        self.assertNotIn("samples_cohort", self.wf["config"],
                         "samples_cohort must stay engine-derived by default")
        rules = {r["name"]: r for r in self.wf["rules"]}
        for name in ("plot_tracks", "ucsc_hub", "igv_report"):
            refs = [v for e in rules[name]["expand_inputs"]
                    for v in e["variables"].values()]
            self.assertIn("config.samples_cohort", refs, name)
        for name in ("merge_bams", "coverage"):
            inputs = " ".join(rules[name].get("input", []))
            self.assertNotIn("samples_cohort", inputs, name)
        self.assertNotIn("not a user-editable key", self.workflow_flat)

    def test_pointer_and_wording_cleanups(self):
        self.assertNotIn("Full pin and environment details are in", self.readme_flat)
        self.assertNotIn("environment-pin details are in", self.readme_flat)
        self.assertIn("`envs/*-pip-lock.txt`", self.readme_flat)
        self.assertIn("seaborn 0.12.2", self.readme_flat)
        self.assertNotIn("and helper rules declare", self.script_linking_flat)
        self.assertIn(
            "rules that call `export_config.py` declare `main.oxoflow` and "
            "`scripts/export_config.py`", self.script_linking_flat)
        self.assertIn("default bulk path", self.verification_flat)
        self.assertIn("`merge_bams` → `coverage` → `annotate_genes` → `ucsc_hub`",
                      self.verification_flat)
        self.assertNotIn("executed in test/run_rules.py with a gtracks stub",
                         self.workflow_flat)
        self.assertNotIn("do not claim it has been", self.workflow_text)
        self.assertNotIn(", live)", self.workflow_flat)


if __name__ == "__main__":
    unittest.main(verbosity=2)
