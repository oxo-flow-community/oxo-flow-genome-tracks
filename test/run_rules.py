#!/usr/bin/env python3
"""Execute rendered rule shells with deterministic stubs (no cluster/conda).

The script reads `oxo-flow debug main.oxoflow`, runs selected rule shells in a
private scratch directory (scripts/fixtures symlinked read-only) with stub
samtools/bamCoverage/gtracks/create_report/sinto/conda on PATH, asserts
numeric outputs, failure/rerun behavior, and mutation sensitivity of the
key fixes. Real bioinformatics tools are NOT installed or exercised here;
the harness is labeled as stub-executed evidence, not a live-tool run.
"""
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OXO = os.environ.get("OXO", "oxo-flow")

STUB_SOURCE = r'''#!/usr/bin/env python3
import json, os, re, struct, sys
TOOL = os.path.basename(sys.argv[0])
ARGV = sys.argv[1:]

def log(**extra):
    path = os.environ.get("STUB_LOG")
    if path:
        rec = {"tool": TOOL, "argv": ARGV}
        rec.update(extra)
        with open(path, "a") as fh:
            fh.write(json.dumps(rec) + "\n")

def env_flag(name):
    return os.environ.get(name, "") == "1"

def should_fail(op=""):
    tool = os.environ.get("STUB_FAIL_TOOL", "")
    exact = os.environ.get("STUB_FAIL_OP", "")
    return tool == TOOL and (not exact or exact == op)

def die(msg, code=2):
    print("stub {}: {}".format(TOOL, msg), file=sys.stderr)
    sys.exit(code)

def opt_value(argv, name):
    i = argv.index(name)
    return argv[i + 1]

def write_file(path, data):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)

if TOOL == "samtools":
    op = ARGV[0] if ARGV else ""
    log(op=op)
    if should_fail(op):
        die("injected failure", 3)
    if op == "merge":
        i = 1
        while i < len(ARGV):
            if ARGV[i] == "-@":
                i += 2
            elif ARGV[i].startswith("-"):
                i += 1
            else:
                break
        if i + 1 > len(ARGV):
            die("merge missing output")
        out, inputs = ARGV[i], ARGV[i + 1:]
        if not inputs:
            die("merge with no inputs")
        chunks = []
        for path in inputs:
            if not os.path.isfile(path):
                die("missing input " + path)
            chunks.append(open(path, "rb").read())
        write_file(out, b"BAMSTUB\n" + b"".join(chunks))
        print("stub merge {} inputs -> {}".format(len(inputs), out))
    elif op == "index":
        i = 1
        target = None
        while i < len(ARGV):
            if ARGV[i] == "-@":
                i += 2
            elif ARGV[i] == "-b":
                i += 1
            else:
                target = ARGV[i]
                i += 1
        if not target or not os.path.isfile(target):
            die("index target missing")
        write_file(target + ".bai", b"BAISTUB\n")
    elif op == "quickcheck":
        target = ARGV[-1] if ARGV else ""
        if not (os.path.isfile(target) and os.path.getsize(target) > 0):
            die("quickcheck failed for " + target, 1)
    elif op == "view":
        if "-H" in ARGV:
            target = ARGV[ARGV.index("-H") + 1]
            if not os.path.isfile(target):
                die("view -H missing " + target)
            print("@HD\tVN:1.6\tSO:coordinate")
        else:
            out = opt_value(ARGV, "-o")
            data = sys.stdin.buffer.read()
            log(stdin_bytes=len(data))
            write_file(out, b"BAMSTUB_VIEW\n" + data)
    else:
        die("unsupported samtools op " + op)

elif TOOL == "bamCoverage":
    if should_fail():
        die("injected failure", 4)
    bam = opt_value(ARGV, "--bam")
    out = opt_value(ARGV, "-o")
    if not os.path.isfile(bam):
        die("missing bam " + bam)
    log(bam=bam, out=out)
    if env_flag("STUB_EMPTY_BIGWIG"):
        sys.exit(0)
    write_file(out, struct.pack("<I", 0x888FFC26) + b"bigWig-stub")
    print("bamCoverage stub processed " + bam)

elif TOOL == "gtracks":
    if should_fail():
        die("injected failure", 5)
    if "--genes" not in ARGV:
        die("missing --genes")
    gi = ARGV.index("--genes")
    pos = ARGV[:gi]
    opts = ARGV[gi:]
    if len(pos) < 3:
        die("gtracks needs coords, >=1 bigWig, output")
    coords, bws, out = pos[0], pos[1:-1], pos[-1]
    if not re.fullmatch(r"[^:]+:[0-9]+-[0-9]+", coords):
        die("bad coordinates " + coords)
    for bw in bws:
        if not (os.path.isfile(bw) and os.path.getsize(bw) > 0):
            die("missing/empty bigWig " + bw)
    genes = opts[opts.index("--genes") + 1]
    if not os.path.isfile(genes):
        die("missing --genes file " + genes)
    def opt(name):
        return opts[opts.index(name) + 1] if name in opts else None
    colors = []
    if "--color-palette" in opts:
        ci = opts.index("--color-palette") + 1
        while ci < len(opts) and not opts[ci].startswith("--"):
            colors.append(opts[ci])
            ci += 1
    for c in colors:
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", c):
            die("bad color argument " + repr(c))
    if len(colors) != len(bws):
        die("color count {} != bigWig count {}".format(len(colors), len(bws)))
    maxval = opt("--max")
    rec = dict(coords=coords, bws=bws, out=out, genes=genes,
               gene_rows=opt("--gene-rows"), genes_height=opt("--genes-height"),
               x_axis=opt("--x-axis"), width=opt("--width"), max=maxval,
               colors=colors)
    log(**rec)
    if env_flag("STUB_EMPTY_PLOT"):
        sys.exit(0)
    write_file(out, ("%PDF-1.4\n" + json.dumps(rec, sort_keys=True) + "\n").encode())

elif TOOL == "create_report":
    if should_fail():
        die("injected failure", 6)
    bed = ARGV[0]
    genome = opt_value(ARGV, "--genome")
    oi = ARGV.index("--output")
    out = ARGV[oi + 1]
    ti = ARGV.index("--tracks") + 1
    tracks = ARGV[ti:oi]
    if not (os.path.isfile(bed) and os.path.getsize(bed) > 0):
        die("missing bed " + bed)
    if not tracks:
        die("no tracks")
    for t in tracks:
        if not (os.path.isfile(t) and os.path.getsize(t) > 0):
            die("missing/empty track " + t)
    log(bed=bed, genome=genome, tracks=tracks, out=out)
    if env_flag("STUB_CREATE_REPORT_EMPTY"):
        sys.exit(0)
    html = (
        "<!DOCTYPE html><html><body>"
        '<label for="collapsible" class="lbl-toggle">Variants</label>'
        '<div data-tracks="{}">{}</div></body></html>\n'.format(
            len(tracks), "|".join(tracks))
    )
    write_file(out, html.encode())

elif TOOL == "sinto":
    op = ARGV[0] if ARGV else ""
    if should_fail(op):
        die("injected failure", 7)
    if op != "filterbarcodes":
        die("unsupported sinto op " + op)
    bam = opt_value(ARGV, "-b")
    meta = opt_value(ARGV, "-c")
    outdir = opt_value(ARGV, "--outdir")
    counts = {}
    with open(meta) as fh:
        for line in fh:
            fields = line.rstrip("\n").split("\t")
            if len(fields) >= 2 and fields[1]:
                counts[fields[1]] = counts.get(fields[1], 0) + 1
    log(op=op, bam=bam, meta=meta, outdir=outdir, counts=counts)
    os.makedirs(outdir, exist_ok=True)
    for group, count in sorted(counts.items()):
        write_file(os.path.join(outdir, group + ".bam"),
                   "SINTO_BAM {} {}\n".format(group, count).encode())

elif TOOL == "conda":
    log()
    if should_fail():
        die("injected failure", 8)
    if ARGV[:2] != ["env", "export"]:
        die("unsupported conda op " + " ".join(ARGV))
    if env_flag("STUB_CONDA_EMPTY"):
        sys.exit(0)
    print("name: {}\nchannels:\n  - conda-forge\ndependencies:\n  - python=3.10.13".format(
        os.environ.get("STUB_CONDA_NAME", "stub-env")))

else:
    die("unknown stub tool " + TOOL)
'''


def run(cmd, **kwargs):
    return subprocess.run(cmd, capture_output=True, text=True, **kwargs)


def parse_debug(text):
    blocks = {}
    chunks = re.split(r"^── Rule: (.+?) ──\s*$", text, flags=re.M)
    # chunks: [preamble, name1, body1, name2, body2, ...]
    for i in range(1, len(chunks), 2):
        name, body = chunks[i].strip(), chunks[i + 1]
        marker = "  Shell (expanded): "
        if marker not in body:
            continue
        shell = body.split(marker, 1)[1]
        dep = re.search(r"^  Dependencies: ", shell, flags=re.M)
        if dep:
            shell = shell[: dep.start()]
        blocks[name] = shell.rstrip("\n")
    return blocks


def line_starting(text, prefix):
    for line in text.splitlines():
        if line.startswith(prefix):
            return line
    raise AssertionError("missing line with prefix: " + prefix)


def debug_block(text, name):
    match = re.search(
        r"^── Rule: " + re.escape(name) + r" ──\s*$(.*?)(?=^── Rule: |\Z)",
        text, flags=re.M | re.S)
    if not match:
        raise AssertionError("debug output missing rule block: " + name)
    return match.group(1)


def strip_bulk_guard(shell):
    """Return (shell without the collision guard, extracted guard block)."""
    start = shell.index('bulk_groups=""')
    end = shell.index("esac\n", start) + len("esac\n")
    return shell[:start] + shell[end:], shell[start:end]


def strip_sc_pair_guard(shell, sc_group):
    """Remove the top sc_group/pair-ID guard block (mutation helper)."""
    start = shell.index('case ",$pair_ids," in\n')
    end = shell.index("esac\n", start) + len("esac\n")
    block = shell[start:end]
    assert '*",%s,"*' % sc_group in block, block
    return shell[:start] + shell[end:], block


def old_cohort_only_guard(sc_group, bulk="untreated,treated"):
    return (
        'bulk_groups="%s"\n'
        'case ",$bulk_groups," in\n'
        '  *",%s,"*) echo "ERROR: single-cell group %s collides with a '
        'bulk group in config.samples_cohort ($bulk_groups); keep sc and '
        'bulk group names disjoint" >&2; exit 1 ;;\n'
        'esac\n' % (bulk, sc_group, sc_group)
    )


def old_subtraction_guard(shell, sc_group):
    """Reconstruct the previous samples_list-minus-pairs_list guard block."""
    all_match = re.search(r'all_samples="([^"]*)"', shell)
    pair_match = re.search(r'pair_ids="([^"]*)"', shell)
    assert all_match and pair_match, "missing rendered fallback guard values"
    return (
        'all_samples="%s"\n'
        'pair_ids="%s"\n'
        'bulk_groups=""\n'
        'IFS=\',\' read -r -a _all_names <<< "$all_samples"\n'
        'for _name in "${_all_names[@]}"; do\n'
        '  [ -n "$_name" ] || continue\n'
        '  if [[ ",$pair_ids," == *",$_name,"* ]]; then continue; fi\n'
        '  bulk_groups="${bulk_groups:+$bulk_groups,}$_name"\n'
        'done\n'
        'case ",$bulk_groups," in\n'
        '  *",%s,"*) echo "ERROR: single-cell group %s collides with a '
        'bulk group in config.samples_list ($bulk_groups); keep sc and bulk '
        'group names disjoint" >&2; exit 1 ;;\n'
        'esac\n'
        % (all_match.group(1), pair_match.group(1), sc_group, sc_group)
    )


def make_run_dir(base, name, workflow_text=None):
    """Create a scratch rule cwd; with workflow_text include main.oxoflow and
    scripts/ so the guard helper runs against the explicit declarations;
    without it the extracted-shell fallback path is exercised."""
    run_dir = base / name
    run_dir.mkdir(parents=True, exist_ok=True)
    if workflow_text is not None:
        (run_dir / "main.oxoflow").write_text(workflow_text)
        (run_dir / "scripts").symlink_to(ROOT / "scripts")
    return run_dir


def seed_sc_inputs(run_dir, groups, samples=("sc1", "sc2")):
    for group in groups:
        for sample in samples:
            side = (run_dir / "results/genome_tracks/sc_bams" / sample
                    / (group + ".bam"))
            side.parent.mkdir(parents=True, exist_ok=True)
            side.write_text("SINTO_BAM {} {}\n".format(group, sample))


class Harness:
    def __init__(self, shells, scratch):
        self.shells = shells
        self.scratch = scratch
        self.log_path = scratch / "stub.log"
        self.bin = scratch / "bin"
        self.bin.mkdir()
        stub = self.bin / "stub_tool.py"
        stub.write_text(STUB_SOURCE)
        stub.chmod(0o755)
        for tool in ("samtools", "bamCoverage", "gtracks", "create_report",
                     "sinto", "conda"):
            (self.bin / tool).symlink_to(stub)
        self.base_env = os.environ.copy()
        self.base_env["PATH"] = str(self.bin) + os.pathsep + self.base_env["PATH"]
        self.base_env["STUB_LOG"] = str(self.log_path)
        self.base_env["LC_ALL"] = "C"

    def reset_log(self):
        if self.log_path.exists():
            self.log_path.unlink()

    def read_log(self):
        if not self.log_path.exists():
            return []
        return [json.loads(line) for line in self.log_path.read_text().splitlines() if line]

    def run_shell(self, name, shell=None, expect=0, extra_env=None, cwd=None):
        shell = self.shells[name] if shell is None else shell
        env = dict(self.base_env)
        if extra_env:
            env.update(extra_env)
        workdir = self.scratch if cwd is None else cwd
        proc = run(["bash", "-c", shell], cwd=workdir, env=env)
        if expect is not None and proc.returncode != expect:
            raise AssertionError(
                "rule {} expected exit {}, got {}\nstdout:\n{}\nstderr:\n{}".format(
                    name, expect, proc.returncode, proc.stdout, proc.stderr))
        return proc

    def check_file(self, rel, nonempty=True):
        path = self.scratch / rel
        if not path.is_file():
            raise AssertionError("missing output " + rel)
        if nonempty and path.stat().st_size == 0:
            raise AssertionError("empty output " + rel)
        return path


def assert_raises_assertion(fn, label):
    try:
        fn()
    except AssertionError:
        return
    raise AssertionError("mutation was NOT detected: " + label)


def main():
    proc = run([OXO, "debug", "main.oxoflow"], cwd=ROOT)
    debug_text = proc.stdout + proc.stderr
    if proc.returncode != 0:
        raise SystemExit("oxo-flow debug failed:\n" + debug_text)
    shells = parse_debug(debug_text)
    required = [
        "annot_export", "gene_list_export", "config_export", "annotate_genes",
        "merge_bams_cohort_untreated", "merge_bams_cohort_treated",
        "coverage_cohort_untreated", "coverage_cohort_treated",
        "split_sc_bam_sinto_sc_sample_sc1", "split_sc_bam_sinto_sc_sample_sc2",
        "split_sc_bam_sc_sample_sc1_sc_group_g1",
        "split_sc_bam_sc_sample_sc1_sc_group_g2",
        "split_sc_bam_sc_sample_sc2_sc_group_g1",
        "split_sc_bam_sc_sample_sc2_sc_group_g2",
        "merge_sc_bams_sc_group_g1", "merge_sc_bams_sc_group_g2",
        "coverage_sc_sc_group_g1", "coverage_sc_sc_group_g2",
        "ucsc_hub", "plot_tracks_Tmem26", "plot_tracks_chr1-1000-2000",
        "make_bed", "igv_report", "env_export_pygenometracks",
        "env_export_sinto", "env_export_igv_reports",
    ]
    missing = [r for r in required if r not in shells]
    if missing:
        raise AssertionError("debug output missing rules: {}".format(missing))
    for name, shell in shells.items():
        if "{{" in shell or "}}" in shell:
            raise AssertionError("double braces in rendered shell for " + name)
        if "bigWigs/chr1-1000-2000.bw" in shell or "merged_bams/chr1-1000-2000.bam" in shell:
            raise AssertionError("pair ID leaked into track inputs: " + name)

    scratch = Path(tempfile.mkdtemp(prefix="genome-tracks-rules-"))
    try:
        for item in ("scripts", "test", "main.oxoflow", "envs"):
            (scratch / item).symlink_to(ROOT / item)
        h = Harness(shells, scratch)
        print("== executed rule shells (stub tools, scratch {})".format(scratch))

        # ---- helper rules (real python3/awk/cp) ----
        h.run_shell("annot_export")
        h.check_file("results/genome_tracks/configs/myData_annot.csv")
        assert (scratch / "results/genome_tracks/configs/myData_annot.csv").read_text() == (
            ROOT / "test/fixtures/annotation.csv").read_text()
        (scratch / "results/genome_tracks/configs/gene_list.csv").write_text("STALE\n")
        h.run_shell("gene_list_export")
        assert (scratch / "results/genome_tracks/configs/gene_list.csv").read_text() == (
            ROOT / "test/fixtures/genes.csv").read_text()
        h.run_shell("config_export")
        exported = json.loads(h.check_file("results/genome_tracks/configs/myData_config.yaml").read_text())
        with open(ROOT / "main.oxoflow", "rb") as fh:
            declared = tomllib.load(fh)["config"]
        assert exported == declared
        assert exported["width"] == "20" and exported["base_buffer"] == "2000"
        assert exported["sc_enabled"] is True and exported["plot_enabled"] is False

        stale_nf = scratch / "results/genome_tracks/genes_not_found.csv"
        stale_nf.parent.mkdir(parents=True, exist_ok=True)
        stale_nf.write_text("StaleGene\n")
        h.run_shell("annotate_genes")
        annot = h.check_file("results/genome_tracks/genes_annotated.tsv").read_text()
        assert annot == (
            "chr1-1000-2000\tchr1\t1000\t2000\t1\t0\n"
            "Tmem26\tchr1\t98000\t103000\t2\t10\n"
        ), repr(annot)
        assert not stale_nf.exists(), "stale genes_not_found.csv not removed"

        # ---- merge_bams: strict + stale clearing + failure injection ----
        h.reset_log()
        for inst, n_in in (("merge_bams_cohort_untreated", 2), ("merge_bams_cohort_treated", 1)):
            h.run_shell(inst)
            bam = h.check_file("results/genome_tracks/merged_bams/" +
                               inst.split("_")[-1] + ".bam")
            h.check_file(str(bam.relative_to(scratch)) + ".bai")
            merges = [r for r in h.read_log() if r["tool"] == "samtools" and r.get("op") == "merge"]
            assert len(merges) >= 1
        merge_inputs = {}
        for rec in h.read_log():
            if rec["tool"] == "samtools" and rec.get("op") == "merge":
                argv = rec["argv"]
                out = argv[argv.index("-@") + 2]
                # argv = [merge, -@, N, out, input...]
                merge_inputs[out] = argv[argv.index("-@") + 3:]
        assert len(merge_inputs["results/genome_tracks/merged_bams/untreated.bam"]) == 2
        assert len(merge_inputs["results/genome_tracks/merged_bams/treated.bam"]) == 1
        stale = scratch / "results/genome_tracks/merged_bams/treated.bam"
        stale.write_bytes(b"STALE")
        (scratch / "results/genome_tracks/merged_bams/treated.bam.bai").write_bytes(b"STALE")
        p = h.run_shell("merge_bams_cohort_treated", expect=None,
                        extra_env={"STUB_FAIL_TOOL": "samtools", "STUB_FAIL_OP": "merge"})
        assert p.returncode != 0, "injected samtools merge failure must propagate"
        assert not stale.exists(), "stale BAM survived a failed merge"
        assert not (scratch / "results/genome_tracks/merged_bams/treated.bam.bai").exists()
        h.run_shell("merge_bams_cohort_treated")

        # ---- coverage: magic bytes, stale clearing, fail-closed, mutation ----
        h.reset_log()
        for inst, group in (("coverage_cohort_untreated", "untreated"),
                            ("coverage_cohort_treated", "treated")):
            h.run_shell(inst)
            bw = h.check_file("results/genome_tracks/bigWigs/{}.bw".format(group))
            assert bw.read_bytes()[:4] == b"\x26\xfc\x8f\x88"
            h.check_file("results/genome_tracks/bigWigs/{}.bw.log".format(group))
            rec = [r for r in h.read_log()
                   if r["tool"] == "bamCoverage" and r.get("out") == str(bw.relative_to(scratch))][-1]
            assert "-p" in rec["argv"] and rec["argv"][rec["argv"].index("-p") + 1] == "4", rec
            assert "max" not in rec["argv"], rec
        stale = scratch / "results/genome_tracks/bigWigs/untreated.bw"
        stale_log = scratch / "results/genome_tracks/bigWigs/untreated.bw.log"
        stale.write_bytes(b"STALE_BW")
        stale_log.write_text("STALE_LOG\n")
        p = h.run_shell("coverage_cohort_untreated", expect=None,
                        extra_env={"STUB_EMPTY_BIGWIG": "1"})
        assert p.returncode != 0, "empty bigWig must fail closed"
        assert not stale.exists()
        assert not stale_log.exists() or stale_log.stat().st_size == 0
        p = h.run_shell("coverage_cohort_untreated", expect=None,
                        extra_env={"STUB_FAIL_TOOL": "bamCoverage"})
        assert p.returncode != 0
        assert not stale.exists()
        h.run_shell("coverage_cohort_untreated")
        # mutation: drop stale removal + non-empty check -> blank-success leaves stale output
        mut = shells["coverage_cohort_untreated"]
        mut = mut.replace('rm -f "$out" "$log"', ": # mutation: no stale clear")
        mut = re.sub(r'^\[ -s "\$out" \].*$', ": # mutation: no validation", mut, flags=re.M)
        stale.write_bytes(b"STALE_MUT")
        p = h.run_shell("coverage_cohort_untreated", shell=mut, expect=None,
                        extra_env={"STUB_EMPTY_BIGWIG": "1"})
        assert p.returncode == 0 and stale.read_bytes() == b"STALE_MUT", (
            "coverage mutation should leak stale output")
        h.run_shell("coverage_cohort_untreated")

        # ---- single-cell chain with stub sinto/samtools ----
        s1 = scratch / "results/genome_tracks/sc_sinto/sc1"
        s1.mkdir(parents=True)
        (s1 / "old.bam").write_text("STALE")
        (s1 / "old.bai").write_text("STALE")
        h.reset_log()
        h.run_shell("split_sc_bam_sinto_sc_sample_sc1")
        assert not (s1 / "old.bam").exists() and not (s1 / "old.bai").exists()
        h.check_file("results/genome_tracks/sc_sinto/sc1/_stage/input.bam")
        h.check_file("results/genome_tracks/sc_sinto/sc1/_stage/input.bam.bai")
        for g in ("g1", "g2"):
            h.check_file("results/genome_tracks/sc_sinto/sc1/{}.bam".format(g))
        recs = h.read_log()
        assert len([r for r in recs if r["tool"] == "sinto"]) == 1
        assert not [r for r in recs if r["tool"] == "samtools" and r.get("op") == "view"]

        h.reset_log()
        h.run_shell("split_sc_bam_sinto_sc_sample_sc2")
        for g in ("g1", "g2"):
            h.check_file("results/genome_tracks/sc_sinto/sc2/{}.bam".format(g))
        recs = h.read_log()
        assert len([r for r in recs if r["tool"] == "sinto"]) == 1
        view_h = [r for r in recs if r["tool"] == "samtools" and r.get("op") == "view"
                  and "-H" in r["argv"]]
        assert len(view_h) == 1, "sc2 should create one header-only BAM for missing g2"

        for sample in ("sc1", "sc2"):
            for group in ("g1", "g2"):
                inst = "split_sc_bam_sc_sample_{}_sc_group_{}".format(sample, group)
                out = scratch / "results/genome_tracks/sc_bams/{}/{}.bam".format(sample, group)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text("STALE")
                h.run_shell(inst)
                src = scratch / "results/genome_tracks/sc_sinto/{}/{}.bam".format(sample, group)
                assert out.read_bytes() == src.read_bytes() and out.stat().st_size > 0

        # Removed samples / similarly prefixed directories left on disk must
        # never enter merge_sc_bams: inputs come only from config.sc_samples.
        for stale_dir in ("ghost", "sc1_extra", "sc10"):
            for group in ("g1", "g2"):
                stale_bam = scratch / "results/genome_tracks/sc_bams" / stale_dir / (group + ".bam")
                stale_bam.parent.mkdir(parents=True, exist_ok=True)
                stale_bam.write_text("STALE_" + stale_dir + "_" + group)

        h.reset_log()
        for group in ("g1", "g2"):
            h.run_shell("merge_sc_bams_sc_group_" + group)
            h.check_file("results/genome_tracks/merged_bams/{}.bam".format(group))
            h.check_file("results/genome_tracks/merged_bams/{}.bam.bai".format(group))
        recs = [r for r in h.read_log() if r["tool"] == "samtools" and r.get("op") == "merge"]
        assert len(recs) == 2
        expected_inputs = {
            "g1": ["results/genome_tracks/sc_bams/{}/g1.bam".format(s) for s in ("sc1", "sc2")],
            "g2": ["results/genome_tracks/sc_bams/{}/g2.bam".format(s) for s in ("sc1", "sc2")],
        }
        for rec in recs:
            out = rec["argv"][3]
            group = out.rsplit("/", 1)[-1].replace(".bam", "")
            assert rec["argv"][4:] == expected_inputs[group], rec["argv"]
            assert not any("ghost" in t or "sc1_extra" in t or "sc10" in t
                           for t in rec["argv"][4:]), rec["argv"]
        for group in ("g1", "g2"):
            sc1 = (scratch / f"results/genome_tracks/sc_bams/sc1/{group}.bam").read_bytes()
            sc2 = (scratch / f"results/genome_tracks/sc_bams/sc2/{group}.bam").read_bytes()
            merged = (scratch / f"results/genome_tracks/merged_bams/{group}.bam").read_bytes()
            assert merged == b"BAMSTUB\n" + sc1 + sc2, (group, merged)
            assert b"STALE_" not in merged, group

        # Sample-removal rerun: sc2 still exists on disk but is removed from
        # config.sc_samples -> only sc1 is merged.
        no_sc2 = shells["merge_sc_bams_sc_group_g1"].replace(
            'samples="sc1,sc2"', 'samples="sc1"', 1)
        h.run_shell("merge_sc_bams_sc_group_g1", shell=no_sc2)
        h.reset_log()
        h.run_shell("merge_sc_bams_sc_group_g1", shell=no_sc2)
        removed_recs = [r for r in h.read_log()
                        if r["tool"] == "samtools" and r.get("op") == "merge"]
        assert len(removed_recs) == 1
        assert removed_recs[0]["argv"][4:] == ["results/genome_tracks/sc_bams/sc1/g1.bam"]
        assert "sc2" not in removed_recs[0]["argv"][4:]
        sc1_g1 = (scratch / "results/genome_tracks/sc_bams/sc1/g1.bam").read_bytes()
        merged_g1 = (scratch / "results/genome_tracks/merged_bams/g1.bam").read_bytes()
        assert merged_g1 == b"BAMSTUB\n" + sc1_g1, merged_g1
        assert b"STALE_" not in merged_g1 and b"SINTO_BAM g1 " in merged_g1

        # Bulk/sc collision guard fallback path (extracted shell outside a
        # workflow tree: no main.oxoflow/scripts): explicit cohort plus
        # samples_list minus pair_ids still fails before stale-output removal.
        shipped_all = 'all_samples="Tmem26,chr1-1000-2000,treated,untreated"'
        fallback_dir = make_run_dir(scratch, "guard_fallback_run")
        seed_sc_inputs(fallback_dir, ("g1",))
        guard_bam = fallback_dir / "results/genome_tracks/merged_bams/g1.bam"
        guard_bai = fallback_dir / "results/genome_tracks/merged_bams/g1.bam.bai"
        guard_bam.parent.mkdir(parents=True, exist_ok=True)
        guard_bam.write_bytes(b"BULK_G1_BAM_SENTINEL")
        guard_bai.write_bytes(b"BULK_G1_BAI_SENTINEL")
        saved_bam, saved_bai = guard_bam.read_bytes(), guard_bai.read_bytes()
        colliding = shells["merge_sc_bams_sc_group_g1"].replace(
            shipped_all,
            'all_samples="Tmem26,chr1-1000-2000,g1,treated,untreated"', 1)
        assert colliding != shells["merge_sc_bams_sc_group_g1"]
        p = h.run_shell("merge_sc_bams_sc_group_g1", shell=colliding, expect=None,
                        cwd=fallback_dir)
        assert p.returncode != 0 and "collides with a bulk group" in p.stderr, p.stderr
        assert guard_bam.read_bytes() == saved_bam and guard_bai.read_bytes() == saved_bai, (
            "collision guard must run before stale-output removal")
        # Mutation self-test: deleting the guard lets the colliding merge run
        # and overwrite the shared bulk output, so the runtime check is real.
        no_guard, guard_block = strip_bulk_guard(colliding)
        assert "collides with a bulk group" in guard_block
        p_mut = h.run_shell("merge_sc_bams_sc_group_g1", shell=no_guard, expect=None,
                            cwd=fallback_dir)
        assert p_mut.returncode == 0, p_mut.stderr
        assert guard_bam.read_bytes() != saved_bam
        guard_bam.write_bytes(saved_bam)
        guard_bai.write_bytes(saved_bai)

        # Missing declared sample fails closed rather than silently skipping.
        missing = shells["merge_sc_bams_sc_group_g1"].replace(
            'samples="sc1,sc2"', 'samples="sc1,missing"', 1)
        p = h.run_shell("merge_sc_bams_sc_group_g1", shell=missing, expect=None)
        assert p.returncode != 0 and "missing single-cell split BAM" in p.stderr, p.stderr
        malformed = shells["merge_sc_bams_sc_group_g1"].replace(
            'samples="sc1,sc2"', 'samples="sc1,"', 1)
        p = h.run_shell("merge_sc_bams_sc_group_g1", shell=malformed, expect=None)
        assert p.returncode != 0 and "malformed config.sc_samples" in p.stderr, p.stderr
        badpath = shells["merge_sc_bams_sc_group_g1"].replace(
            'samples="sc1,sc2"', 'samples="sc1,../ghost"', 1)
        p = h.run_shell("merge_sc_bams_sc_group_g1", shell=badpath, expect=None)
        assert p.returncode != 0 and "invalid sample id" in p.stderr, p.stderr

        # Mutation: restoring the old broad sc_bams glob merges stale dirs.
        mut = re.sub(
            r'(?m)^samples=.*?samtools merge -@ 4 "\$out" "\$\{bamlist\[@\]\}"',
            'samtools merge -@ 4 "$out" results/genome_tracks/sc_bams/*/g1.bam',
            shells["merge_sc_bams_sc_group_g1"], count=1, flags=re.S)
        assert "bamlist" not in mut and "sc_bams/*/g1.bam" in mut
        h.reset_log()
        h.run_shell("merge_sc_bams_sc_group_g1", shell=mut)
        mut_recs = [r for r in h.read_log()
                    if r["tool"] == "samtools" and r.get("op") == "merge"]
        assert len(mut_recs) == 1
        assert any("ghost/g1.bam" in t for t in mut_recs[0]["argv"][4:]), mut_recs[0]
        mut_merged = (scratch / "results/genome_tracks/merged_bams/g1.bam").read_bytes()
        assert b"STALE_ghost_g1" in mut_merged and b"STALE_sc10_g1" in mut_merged
        for group in ("g1", "g2"):
            h.run_shell("coverage_sc_sc_group_" + group)
            bw = h.check_file("results/genome_tracks/bigWigs/{}.bw".format(group))
            assert bw.read_bytes()[:4] == b"\x26\xfc\x8f\x88"
            rec = [r for r in h.read_log()
                   if r["tool"] == "bamCoverage" and r.get("out") == str(bw.relative_to(scratch))][-1]
            assert "-p" in rec["argv"] and rec["argv"][rec["argv"].index("-p") + 1] == "4", rec
            assert "max" not in rec["argv"], rec
        # collision guard on sc coverage fallback path: fail before removing
        # a shared bigWig when the workflow file/helper are unavailable.
        sc_bw = fallback_dir / "results/genome_tracks/bigWigs/g1.bw"
        sc_log = fallback_dir / "results/genome_tracks/bigWigs/g1.bw.log"
        sc_bw.parent.mkdir(parents=True, exist_ok=True)
        sc_bw.write_bytes(b"BULK_G1_BW_SENTINEL")
        sc_log.write_bytes(b"BULK_G1_LOG_SENTINEL")
        saved_bw, saved_log = sc_bw.read_bytes(), sc_log.read_bytes()
        colliding_cov = shells["coverage_sc_sc_group_g1"].replace(
            shipped_all,
            'all_samples="Tmem26,chr1-1000-2000,g1,treated,untreated"', 1)
        assert colliding_cov != shells["coverage_sc_sc_group_g1"]
        p = h.run_shell("coverage_sc_sc_group_g1", shell=colliding_cov,
                        expect=None, cwd=fallback_dir)
        assert p.returncode != 0 and "collides with a bulk group" in p.stderr, p.stderr
        assert sc_bw.read_bytes() == saved_bw and sc_log.read_bytes() == saved_log, (
            "coverage_sc collision guard must run before stale-output removal")
        # Fallback path normal config (no workflow tree): a non-colliding sc
        # group still passes the guard and executes both sc rules.
        fallback_ok_dir = make_run_dir(scratch, "guard_fallback_ok")
        seed_sc_inputs(fallback_ok_dir, ("g1",))
        h.run_shell("merge_sc_bams_sc_group_g1", cwd=fallback_ok_dir)
        fb_bam = fallback_ok_dir / "results/genome_tracks/merged_bams/g1.bam"
        assert fb_bam.is_file() and fb_bam.stat().st_size > 0
        h.run_shell("coverage_sc_sc_group_g1", cwd=fallback_ok_dir)
        fb_bw = fallback_ok_dir / "results/genome_tracks/bigWigs/g1.bw"
        assert fb_bw.is_file() and fb_bw.read_bytes()[:4] == b"\x26\xfc\x8f\x88"
        # fail-closed on sc coverage as well
        bw = scratch / "results/genome_tracks/bigWigs/g1.bw"
        bw.write_bytes(b"STALE")
        p = h.run_shell("coverage_sc_sc_group_g1", expect=None,
                        extra_env={"STUB_EMPTY_BIGWIG": "1"})
        assert p.returncode != 0 and not bw.exists()
        h.run_shell("coverage_sc_sc_group_g1")

        # ---- extra [[sample_groups]] entries: engine expands bulk {sample}
        # rules over EVERY entry, so the guard helper must cover all explicit
        # [[sample_groups]] declarations, not just cohort.
        wf_src = (ROOT / "main.oxoflow").read_text()
        extra_groups = (
            '\n[[sample_groups]]\nname = "batch"\nsamples = ["b1", "b2"]\n'
            '[[sample_groups]]\nname = "second"\nsamples = ["c1"]\n'
        )
        marker = "\n[[values]]\n"
        extra_text = (wf_src[:wf_src.index(marker)] + extra_groups
                      + wf_src[wf_src.index(marker):])
        extra_text = extra_text.replace(
            'sc_groups = "g1,g2"', 'sc_groups = "g1,b1,c1"')
        extra_text = extra_text.replace(
            'values = ["g1", "g2"]', 'values = ["g1", "b1", "c1"]')
        extra_wf = scratch / "extra_groups.oxoflow"
        extra_wf.write_text(extra_text)
        # The sc guard helper parses cwd/main.oxoflow; point scratch's
        # main.oxoflow at this explicit workflow for the executed shells.
        scratch_main = scratch / "main.oxoflow"
        assert scratch_main.is_symlink()
        scratch_main.unlink()
        scratch_main.write_text(extra_text)
        extra_proc = run([OXO, "debug", str(extra_wf)], cwd=ROOT)
        extra_debug = extra_proc.stdout + extra_proc.stderr
        assert extra_proc.returncode == 0, extra_debug[-2000:]
        extra_shells = parse_debug(extra_debug)
        for inst in (
                "merge_bams_batch_b1", "merge_bams_batch_b2",
                "merge_bams_second_c1", "coverage_batch_b1",
                "coverage_batch_b2", "coverage_second_c1",
                "merge_sc_bams_sc_group_b1", "merge_sc_bams_sc_group_c1",
                "coverage_sc_sc_group_b1", "coverage_sc_sc_group_c1",
                "merge_sc_bams_sc_group_g1", "coverage_sc_sc_group_g1"):
            assert inst in extra_shells, "missing extra-group instance: " + inst
        for rule, out in (
                ("merge_bams_batch_b1", "merged_bams/b1.bam"),
                ("merge_sc_bams_sc_group_b1", "merged_bams/b1.bam"),
                ("merge_bams_second_c1", "merged_bams/c1.bam"),
                ("merge_sc_bams_sc_group_c1", "merged_bams/c1.bam"),
                ("coverage_batch_b1", "bigWigs/b1.bw"),
                ("coverage_sc_sc_group_b1", "bigWigs/b1.bw"),
                ("coverage_second_c1", "bigWigs/c1.bw"),
                ("coverage_sc_sc_group_c1", "bigWigs/c1.bw")):
            block = debug_block(extra_debug, rule)
            assert 'Outputs: ["results/genome_tracks/%s"]' % out in block, (
                rule, out)
        extra_all = ('all_samples="Tmem26,b1,b2,c1,'
                     'chr1-1000-2000,treated,untreated"')
        for inst in ("merge_sc_bams_sc_group_g1", "merge_sc_bams_sc_group_b1",
                     "merge_sc_bams_sc_group_c1", "coverage_sc_sc_group_b1",
                     "coverage_sc_sc_group_c1"):
            assert extra_all in extra_shells[inst], inst
            assert 'pair_ids="Tmem26,chr1-1000-2000"' in extra_shells[inst], inst
        for group in ("b1", "c1"):
            for sample in ("sc1", "sc2"):
                side = (scratch / "results/genome_tracks/sc_bams" / sample
                        / (group + ".bam"))
                side.parent.mkdir(parents=True, exist_ok=True)
                side.write_text("SINTO_BAM {} {}\n".format(group, sample))
            bam = scratch / ("results/genome_tracks/merged_bams/{}.bam".format(group))
            bam.parent.mkdir(parents=True, exist_ok=True)
            bam.write_bytes(("BULK_BAM_SENTINEL_" + group).encode())
            bw = scratch / ("results/genome_tracks/bigWigs/{}.bw".format(group))
            bw.parent.mkdir(parents=True, exist_ok=True)
            bw.write_bytes(("BULK_BW_SENTINEL_" + group).encode())
            for rule in ("merge_sc_bams_sc_group_" + group,
                         "coverage_sc_sc_group_" + group):
                target = bam if rule.startswith("merge_sc") else bw
                before = target.read_bytes()
                p = h.run_shell(rule, shell=extra_shells[rule], expect=None)
                assert p.returncode != 0 and "collides with a bulk group" in p.stderr, (
                    rule, p.stderr)
                assert target.read_bytes() == before, (
                    rule + ": guard must run before stale-output removal")
        # Mutation 1: removing the guard lets the extra-group sc rule run and
        # overwrite the shared bulk output sentinel.
        no_guard, guard_block = strip_bulk_guard(
            extra_shells["merge_sc_bams_sc_group_b1"])
        assert "collides with a bulk group" in guard_block
        bulk_b1_bam = scratch / "results/genome_tracks/merged_bams/b1.bam"
        bulk_b1_bam.write_bytes(b"BULK_BAM_SENTINEL_b1")
        p_mut = h.run_shell("merge_sc_bams_sc_group_b1", shell=no_guard, expect=None)
        assert p_mut.returncode == 0, p_mut.stderr
        assert bulk_b1_bam.read_bytes() != b"BULK_BAM_SENTINEL_b1"
        assert bulk_b1_bam.read_bytes().startswith(b"BAMSTUB\n")
        no_guard_cov, _ = strip_bulk_guard(
            extra_shells["coverage_sc_sc_group_b1"])
        bulk_b1_bw = scratch / "results/genome_tracks/bigWigs/b1.bw"
        bulk_b1_bw.write_bytes(b"BULK_BW_SENTINEL_b1")
        p_mut = h.run_shell("coverage_sc_sc_group_b1", shell=no_guard_cov, expect=None)
        assert p_mut.returncode == 0, p_mut.stderr
        assert bulk_b1_bw.read_bytes()[:4] == b"\x26\xfc\x8f\x88"
        # Mutation 2: the old cohort-only guard misses the extra-group
        # collision (returns 0 and overwrites/deletes the shared output).
        for inst, target_name, sentinel in (
                ("merge_sc_bams_sc_group_b1", "merged_bams/b1.bam",
                 b"BULK_BAM_SENTINEL_b1"),
                ("coverage_sc_sc_group_b1", "bigWigs/b1.bw",
                 b"BULK_BW_SENTINEL_b1")):
            shell = extra_shells[inst]
            _, block = strip_bulk_guard(shell)
            old_shell = shell.replace(block, old_cohort_only_guard("b1"), 1)
            assert old_shell != shell
            target = scratch / "results/genome_tracks" / target_name
            target.write_bytes(sentinel)
            p_old = h.run_shell(inst, shell=old_shell, expect=None)
            assert p_old.returncode == 0, (
                inst + " old cohort-only guard unexpectedly failed: " + p_old.stderr)
            assert target.read_bytes() != sentinel, (
                inst + ": old cohort-only guard missed the extra-group collision")
        # Pair IDs in config.samples_list are plot targets, not sc groups:
        # a workflow/run whose sc_group equals a pair ID must fail closed in
        # targeted sc runs before touching seeded sentinels (previously the
        # sc-side guard missed this and overwrote Tmem26.bam).
        pair_text = wf_src.replace(
            'sc_groups = "g1,g2"', 'sc_groups = "Tmem26,g2"')
        pair_text = pair_text.replace(
            'values = ["g1", "g2"]', 'values = ["Tmem26", "g2"]')
        pair_wf = scratch / "pair_group.oxoflow"
        pair_wf.write_text(pair_text)
        scratch_main.write_text(pair_text)
        pair_proc = run([OXO, "debug", str(pair_wf)], cwd=ROOT)
        assert pair_proc.returncode == 0, (pair_proc.stdout + pair_proc.stderr)[-2000:]
        pair_debug = pair_proc.stdout + pair_proc.stderr
        pair_shells = parse_debug(pair_debug)
        pair_dir = make_run_dir(scratch, "pair_group_run", pair_text)
        seed_sc_inputs(pair_dir, ("Tmem26",))
        tmem_bam = pair_dir / "results/genome_tracks/merged_bams/Tmem26.bam"
        tmem_bai = pair_dir / "results/genome_tracks/merged_bams/Tmem26.bam.bai"
        tmem_bw = pair_dir / "results/genome_tracks/bigWigs/Tmem26.bw"
        tmem_bam.parent.mkdir(parents=True, exist_ok=True)
        tmem_bw.parent.mkdir(parents=True, exist_ok=True)
        tmem_bam.write_bytes(b"PAIR_GROUP_BAM_SENTINEL")
        tmem_bai.write_bytes(b"PAIR_GROUP_BAI_SENTINEL")
        tmem_bw.write_bytes(b"PAIR_GROUP_BW_SENTINEL")
        for rule, target, sentinel in (
                ("merge_sc_bams_sc_group_Tmem26", tmem_bam,
                 b"PAIR_GROUP_BAM_SENTINEL"),
                ("coverage_sc_sc_group_Tmem26", tmem_bw,
                 b"PAIR_GROUP_BW_SENTINEL")):
            p = h.run_shell(rule, shell=pair_shells[rule], expect=None,
                            cwd=pair_dir)
            assert p.returncode != 0 and "configured pair ID" in p.stderr, (
                rule, p.stderr)
            assert target.read_bytes() == sentinel, (
                rule + ": sc_group/pair-ID guard must run before deletion")
        assert tmem_bai.read_bytes() == b"PAIR_GROUP_BAI_SENTINEL"
        helper_proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts/export_config.py"),
             "--sc-group-names", str(pair_wf)],
            capture_output=True, text=True)
        assert helper_proc.returncode != 0 and (
            "collides with a [[pairs]] pair_id" in helper_proc.stderr), (
            helper_proc.stdout, helper_proc.stderr)
        # Extracted-shell fallback (no workflow files) also rejects an
        # sc_group equal to a pair ID before deleting seeded outputs.
        pair_iso = make_run_dir(scratch, "pair_group_isolated")
        iso_tmem = pair_iso / "results/genome_tracks/merged_bams/Tmem26.bam"
        iso_tmem.parent.mkdir(parents=True, exist_ok=True)
        iso_tmem.write_bytes(b"ISO_PAIR_GROUP_SENTINEL")
        p = h.run_shell("merge_sc_bams_sc_group_Tmem26",
                        shell=pair_shells["merge_sc_bams_sc_group_Tmem26"],
                        expect=None, cwd=pair_iso)
        assert p.returncode != 0 and "configured pair ID" in p.stderr, p.stderr
        assert iso_tmem.read_bytes() == b"ISO_PAIR_GROUP_SENTINEL"
        # Mutation: removing the sc_group/pair-ID guard lets targeted
        # merge_sc_bams overwrite the seeded pair sentinel.
        pair_mut, _ = strip_sc_pair_guard(
            pair_shells["merge_sc_bams_sc_group_Tmem26"], "Tmem26")
        tmem_bam.write_bytes(b"PAIR_GROUP_BAM_SENTINEL")
        p_mut = h.run_shell("merge_sc_bams_sc_group_Tmem26",
                            shell=pair_mut, expect=None, cwd=pair_dir)
        assert p_mut.returncode == 0, p_mut.stderr
        assert tmem_bam.read_bytes() != b"PAIR_GROUP_BAM_SENTINEL"
        tmem_bam.write_bytes(b"PAIR_GROUP_BAM_SENTINEL")

        # Pair ID colliding with a bulk sample (valid engine workflow;
        # validate/lint rc=0): the guard must fail closed instead of
        # subtracting the real bulk sample out of samples_list. Test both the
        # explicit workflow-file helper path and the extracted-shell fallback.
        overlap_text = wf_src.replace(
            'pair_id = "chr1-1000-2000"', 'pair_id = "treated"')
        overlap_text = overlap_text.replace(
            'experiment = "chr1-1000-2000"', 'experiment = "treated"')
        overlap_text = overlap_text.replace(
            'sc_groups = "g1,g2"', 'sc_groups = "g1,treated"')
        overlap_text = overlap_text.replace(
            'values = ["g1", "g2"]', 'values = ["g1", "treated"]')
        overlap_wf = scratch / "pair_overlap.oxoflow"
        overlap_wf.write_text(overlap_text)
        val_proc = run([OXO, "validate", str(overlap_wf)], cwd=ROOT)
        assert val_proc.returncode == 0, (
            val_proc.stdout + val_proc.stderr)[-1000:]
        overlap_proc = run([OXO, "debug", str(overlap_wf)], cwd=ROOT)
        overlap_debug = overlap_proc.stdout + overlap_proc.stderr
        assert overlap_proc.returncode == 0, overlap_debug[-2000:]
        overlap_shells = parse_debug(overlap_debug)
        assert ('all_samples="Tmem26,treated,untreated"'
                in overlap_shells["merge_sc_bams_sc_group_treated"])
        assert ('pair_ids="Tmem26,treated"'
                in overlap_shells["merge_sc_bams_sc_group_treated"])
        overlap_dir = make_run_dir(
            scratch, "pair_overlap_run", overlap_text)
        seed_sc_inputs(overlap_dir, ("treated", "g1"))
        ov_bam = overlap_dir / "results/genome_tracks/merged_bams/treated.bam"
        ov_bw = overlap_dir / "results/genome_tracks/bigWigs/treated.bw"
        ov_bam.parent.mkdir(parents=True, exist_ok=True)
        ov_bw.parent.mkdir(parents=True, exist_ok=True)
        ov_bam.write_bytes(b"BULK_TREATED_BAM_SENTINEL")
        ov_bw.write_bytes(b"BULK_TREATED_BW_SENTINEL")
        for rule, target, sentinel in (
                ("merge_sc_bams_sc_group_treated", ov_bam,
                 b"BULK_TREATED_BAM_SENTINEL"),
                ("coverage_sc_sc_group_treated", ov_bw,
                 b"BULK_TREATED_BW_SENTINEL"),
                ("merge_sc_bams_sc_group_g1",
                 overlap_dir / "results/genome_tracks/merged_bams/g1.bam",
                 None)):
            if sentinel is None:
                target.write_bytes(b"G1_SENTINEL")
                sentinel = b"G1_SENTINEL"
            p = h.run_shell(rule, shell=overlap_shells[rule], expect=None,
                            cwd=overlap_dir)
            assert p.returncode != 0 and (
                "configured pair ID" in p.stderr
                or ("pair_id" in p.stderr
                    and "collides with a bulk sample name" in p.stderr)), (
                rule, p.stderr)
            assert target.read_bytes() == sentinel, (
                rule + ": pair/bulk collision guard must run before deletion")
        # Extracted-shell fallback (no main.oxoflow/scripts) also fails closed
        # when a pair ID overlaps the explicit cohort bulk samples.
        isolated_dir = make_run_dir(scratch, "pair_overlap_isolated")
        seed_sc_inputs(isolated_dir, ("treated",))
        iso_bam = isolated_dir / "results/genome_tracks/merged_bams/treated.bam"
        iso_bw = isolated_dir / "results/genome_tracks/bigWigs/treated.bw"
        iso_bam.parent.mkdir(parents=True, exist_ok=True)
        iso_bw.parent.mkdir(parents=True, exist_ok=True)
        iso_bam.write_bytes(b"ISO_BAM_SENTINEL")
        iso_bw.write_bytes(b"ISO_BW_SENTINEL")
        for rule, target, sentinel in (
                ("merge_sc_bams_sc_group_treated", iso_bam,
                 b"ISO_BAM_SENTINEL"),
                ("coverage_sc_sc_group_treated", iso_bw,
                 b"ISO_BW_SENTINEL")):
            p = h.run_shell(rule, shell=overlap_shells[rule], expect=None,
                            cwd=isolated_dir)
            assert p.returncode != 0 and "configured pair ID" in p.stderr, (
                rule, p.stderr)
            assert target.read_bytes() == sentinel, rule
        # Mutations: removing both the sc_group/pair-ID guard and the bulk
        # guard, or restoring the previous fragile samples_list-minus-
        # pairs_list subtraction, lets the overlap overwrite the sentinels.
        no_pair_ov, _ = strip_sc_pair_guard(
            overlap_shells["merge_sc_bams_sc_group_treated"], "treated")
        no_guard_ov, ov_block = strip_bulk_guard(no_pair_ov)
        assert "collides with a bulk group" in ov_block
        ov_bam.write_bytes(b"BULK_TREATED_BAM_SENTINEL")
        p_mut = h.run_shell("merge_sc_bams_sc_group_treated",
                            shell=no_guard_ov, expect=None, cwd=overlap_dir)
        assert p_mut.returncode == 0, p_mut.stderr
        assert ov_bam.read_bytes() != b"BULK_TREATED_BAM_SENTINEL"
        no_pair_old, _ = strip_sc_pair_guard(
            overlap_shells["merge_sc_bams_sc_group_treated"], "treated")
        old_ov = no_pair_old.replace(
            ov_block, old_subtraction_guard(
                overlap_shells["merge_sc_bams_sc_group_treated"], "treated"), 1)
        ov_bam.write_bytes(b"BULK_TREATED_BAM_SENTINEL")
        p_old = h.run_shell("merge_sc_bams_sc_group_treated",
                            shell=old_ov, expect=None, cwd=overlap_dir)
        assert p_old.returncode == 0, p_old.stderr
        assert ov_bam.read_bytes() != b"BULK_TREATED_BAM_SENTINEL"
        no_pair_cov, _ = strip_sc_pair_guard(
            overlap_shells["coverage_sc_sc_group_treated"], "treated")
        _, cov_block = strip_bulk_guard(no_pair_cov)
        old_cov = no_pair_cov.replace(
            cov_block, old_subtraction_guard(
                overlap_shells["coverage_sc_sc_group_treated"], "treated"), 1)
        ov_bw.write_bytes(b"BULK_TREATED_BW_SENTINEL")
        p_old = h.run_shell("coverage_sc_sc_group_treated",
                            shell=old_cov, expect=None, cwd=overlap_dir)
        assert p_old.returncode == 0, p_old.stderr
        assert ov_bw.read_bytes()[:4] == b"\x26\xfc\x8f\x88"
        # Pair overlap inside an extra [[sample_groups]] entry (multiple
        # groups/pairs): pair_id b1 == batch sample b1 fails closed for every
        # sc rule, with no sentinel deletion.
        multi_text = (wf_src[:wf_src.index(marker)] +
                      '\n[[sample_groups]]\nname = "batch"\n'
                      'samples = ["b1", "b2"]\n' +
                      wf_src[wf_src.index(marker):])
        multi_text = multi_text.replace(
            'pair_id = "chr1-1000-2000"', 'pair_id = "b1"')
        multi_text = multi_text.replace(
            'experiment = "chr1-1000-2000"', 'experiment = "b1"')
        multi_text = multi_text.replace(
            'sc_groups = "g1,g2"', 'sc_groups = "g1,b2"')
        multi_text = multi_text.replace(
            'values = ["g1", "g2"]', 'values = ["g1", "b2"]')
        multi_wf = scratch / "multi_pair_overlap.oxoflow"
        multi_wf.write_text(multi_text)
        val_proc = run([OXO, "validate", str(multi_wf)], cwd=ROOT)
        assert val_proc.returncode == 0, (
            val_proc.stdout + val_proc.stderr)[-1000:]
        multi_proc = run([OXO, "debug", str(multi_wf)], cwd=ROOT)
        multi_debug = multi_proc.stdout + multi_proc.stderr
        assert multi_proc.returncode == 0, multi_debug[-2000:]
        multi_shells = parse_debug(multi_debug)
        for inst in ("merge_bams_batch_b1", "merge_bams_batch_b2",
                     "coverage_batch_b1", "merge_sc_bams_sc_group_b2",
                     "coverage_sc_sc_group_b2"):
            assert inst in multi_shells, inst
        multi_dir = make_run_dir(scratch, "multi_pair_overlap_run", multi_text)
        seed_sc_inputs(multi_dir, ("b2",))
        mbam = multi_dir / "results/genome_tracks/merged_bams/b2.bam"
        mbw = multi_dir / "results/genome_tracks/bigWigs/b2.bw"
        mbam.parent.mkdir(parents=True, exist_ok=True)
        mbw.parent.mkdir(parents=True, exist_ok=True)
        mbam.write_bytes(b"MULTI_BAM_SENTINEL")
        mbw.write_bytes(b"MULTI_BW_SENTINEL")
        for rule, target, sentinel in (
                ("merge_sc_bams_sc_group_b2", mbam, b"MULTI_BAM_SENTINEL"),
                ("coverage_sc_sc_group_b2", mbw, b"MULTI_BW_SENTINEL")):
            p = h.run_shell(rule, shell=multi_shells[rule], expect=None,
                            cwd=multi_dir)
            assert p.returncode != 0 and "pair_id" in p.stderr and (
                "collides with a bulk sample name" in p.stderr), (rule, p.stderr)
            assert target.read_bytes() == sentinel, rule
        # Duplicate identifiers creating ambiguity (same bulk sample in two
        # [[sample_groups]] entries): the helper fails closed before deletion.
        dup_text = (wf_src[:wf_src.index(marker)] +
                    '\n[[sample_groups]]\nname = "batch"\n'
                    'samples = ["treated"]\n' +
                    wf_src[wf_src.index(marker):])
        dup_wf = scratch / "duplicate_sample.oxoflow"
        dup_wf.write_text(dup_text)
        dup_proc = run([OXO, "debug", str(dup_wf)], cwd=ROOT)
        dup_debug = dup_proc.stdout + dup_proc.stderr
        assert dup_proc.returncode == 0, dup_debug[-2000:]
        dup_shells = parse_debug(dup_debug)
        dup_dir = make_run_dir(scratch, "duplicate_sample_run", dup_text)
        seed_sc_inputs(dup_dir, ("g1",))
        dup_bam = dup_dir / "results/genome_tracks/merged_bams/g1.bam"
        dup_bam.parent.mkdir(parents=True, exist_ok=True)
        dup_bam.write_bytes(b"DUP_BAM_SENTINEL")
        for rule in ("merge_sc_bams_sc_group_g1", "coverage_sc_sc_group_g1"):
            p = h.run_shell(rule, shell=dup_shells[rule], expect=None,
                            cwd=dup_dir)
            assert p.returncode != 0 and "duplicate bulk sample id" in p.stderr, (
                rule, p.stderr)
            assert dup_bam.read_bytes() == b"DUP_BAM_SENTINEL", rule
        # Restore scratch's main.oxoflow symlink for any later checks.
        scratch_main.unlink()
        scratch_main.symlink_to(ROOT / "main.oxoflow")

        # ---- runtime --samples overrides: engine-rendered samples_list /
        # pairs_list are authoritative; runtime bulk additions must be checked
        # and pair-name ambiguity must fail closed.
        def with_runtime(shell, samples, pairs):
            updated = shell.replace(
                'all_samples="Tmem26,chr1-1000-2000,treated,untreated"',
                'all_samples="%s"' % samples, 1)
            updated = updated.replace(
                'pair_ids="Tmem26,chr1-1000-2000"',
                'pair_ids="%s"' % pairs, 1)
            assert updated != shell
            return updated

        static_pairs = "Tmem26,chr1-1000-2000"
        for rule in ("merge_sc_bams_sc_group_g1",
                     "coverage_sc_sc_group_g1"):
            rt_dir = make_run_dir(scratch, "runtime_g1_run_" + rule, wf_src)
            seed_sc_inputs(rt_dir, ("g1",))
            rt_bam = rt_dir / "results/genome_tracks/merged_bams/g1.bam"
            rt_bw = rt_dir / "results/genome_tracks/bigWigs/g1.bw"
            rt_bam.parent.mkdir(parents=True, exist_ok=True)
            rt_bw.parent.mkdir(parents=True, exist_ok=True)
            rt_bam.write_bytes(b"RT_BAM_SENTINEL")
            rt_bw.write_bytes(b"RT_BW_SENTINEL")
            rt_shell = with_runtime(
                shells[rule], "untreated,treated,g1", static_pairs)
            p = h.run_shell(rule, shell=rt_shell, expect=None, cwd=rt_dir)
            assert p.returncode != 0 and "collides with a bulk group" in p.stderr, (
                rule, p.stderr)
            assert rt_bam.read_bytes() == b"RT_BAM_SENTINEL", rule
            assert rt_bw.read_bytes() == b"RT_BW_SENTINEL", rule
        # Normal non-collision runtime override (+@sheet extra x1): guard
        # passes and both sc rules execute.
        rt_ok_dir = make_run_dir(scratch, "runtime_x1_ok", wf_src)
        seed_sc_inputs(rt_ok_dir, ("g1",))
        rt_ok = with_runtime(
            shells["merge_sc_bams_sc_group_g1"],
            "untreated,treated,x1", static_pairs)
        h.run_shell("merge_sc_bams_sc_group_g1", shell=rt_ok,
                    cwd=rt_ok_dir)
        assert (rt_ok_dir / "results/genome_tracks/merged_bams/g1.bam"
                ).is_file()
        rt_ok_cov = with_runtime(
            shells["coverage_sc_sc_group_g1"],
            "untreated,treated,x1", static_pairs)
        h.run_shell("coverage_sc_sc_group_g1", shell=rt_ok_cov,
                    cwd=rt_ok_dir)
        rt_ok_bw = rt_ok_dir / "results/genome_tracks/bigWigs/g1.bw"
        assert rt_ok_bw.is_file() and rt_ok_bw.read_bytes()[:4] == (
            b"\x26\xfc\x8f\x88")
        # Runtime filter form (--samples=untreated): pairs_list rendered empty;
        # the selected runtime bulk sample is authoritative.
        rt_filter_dir = make_run_dir(scratch, "runtime_filter_ok", wf_src)
        seed_sc_inputs(rt_filter_dir, ("g1",))
        rt_filter = with_runtime(
            shells["merge_sc_bams_sc_group_g1"], "untreated", "")
        h.run_shell("merge_sc_bams_sc_group_g1", shell=rt_filter,
                    cwd=rt_filter_dir)
        # Runtime pair-name overlap (sheet adds bulk sample Tmem26 while
        # pairs_list also has Tmem26) fails closed before deletion.
        rt_amb_dir = make_run_dir(scratch, "runtime_pair_amb", wf_src)
        seed_sc_inputs(rt_amb_dir, ("g1",))
        amb_bam = rt_amb_dir / "results/genome_tracks/merged_bams/g1.bam"
        amb_bw = rt_amb_dir / "results/genome_tracks/bigWigs/g1.bw"
        amb_bam.parent.mkdir(parents=True, exist_ok=True)
        amb_bw.parent.mkdir(parents=True, exist_ok=True)
        amb_bam.write_bytes(b"AMB_BAM_SENTINEL")
        amb_bw.write_bytes(b"AMB_BW_SENTINEL")
        for rule in ("merge_sc_bams_sc_group_g1",
                     "coverage_sc_sc_group_g1"):
            amb_shell = with_runtime(
                shells[rule], "untreated,treated,Tmem26", static_pairs)
            p = h.run_shell(rule, shell=amb_shell, expect=None, cwd=rt_amb_dir)
            assert p.returncode != 0 and "overlap" in p.stderr, (rule, p.stderr)
            assert amb_bam.read_bytes() == b"AMB_BAM_SENTINEL", rule
            assert amb_bw.read_bytes() == b"AMB_BW_SENTINEL", rule
        # Runtime +@sheet adding ALL declared pair IDs renders the same name
        # set as the baseline union (review round-4 residual bypass); it must
        # fail closed through the overlap check, never take a set shortcut.
        rt_allpair_dir = make_run_dir(scratch, "runtime_allpairs", wf_src)
        seed_sc_inputs(rt_allpair_dir, ("g1",))
        ap_bam = rt_allpair_dir / "results/genome_tracks/merged_bams/g1.bam"
        ap_bw = rt_allpair_dir / "results/genome_tracks/bigWigs/g1.bw"
        ap_bam.parent.mkdir(parents=True, exist_ok=True)
        ap_bw.parent.mkdir(parents=True, exist_ok=True)
        ap_bam.write_bytes(b"AP_BAM_SENTINEL")
        ap_bw.write_bytes(b"AP_BW_SENTINEL")
        for rule in ("merge_sc_bams_sc_group_g1",
                     "coverage_sc_sc_group_g1"):
            ap_shell = with_runtime(
                shells[rule], "untreated,treated,Tmem26,chr1-1000-2000",
                static_pairs)
            p = h.run_shell(rule, shell=ap_shell, expect=None,
                            cwd=rt_allpair_dir)
            assert p.returncode != 0 and "overlap" in p.stderr and (
                "cannot distinguish" in p.stderr), (rule, p.stderr)
            assert ap_bam.read_bytes() == b"AP_BAM_SENTINEL", rule
            assert ap_bw.read_bytes() == b"AP_BW_SENTINEL", rule
        # Extracted-shell fallback with runtime +@sheet adds g1 with no
        # workflow files: fallback uses rendered lists and catches g1.
        rt_fb_dir = make_run_dir(scratch, "runtime_fallback_g1")
        seed_sc_inputs(rt_fb_dir, ("g1",))
        fb_sentinel = rt_fb_dir / "results/genome_tracks/merged_bams/g1.bam"
        fb_sentinel.parent.mkdir(parents=True, exist_ok=True)
        fb_sentinel.write_bytes(b"FB_RT_SENTINEL")
        fb_shell = with_runtime(
            shells["merge_sc_bams_sc_group_g1"],
            "untreated,treated,g1", static_pairs)
        p = h.run_shell("merge_sc_bams_sc_group_g1", shell=fb_shell,
                        expect=None, cwd=rt_fb_dir)
        assert p.returncode != 0 and "collides with a bulk group" in p.stderr, (
            p.stderr)
        assert fb_sentinel.read_bytes() == b"FB_RT_SENTINEL"
        # Extracted-shell fallback all-pair sheets (both orders) render the
        # baseline name set and must fail closed as runtime overlap.
        for label, order in (
                ("sheet-order", "untreated,treated,Tmem26,chr1-1000-2000"),
                ("decl-order", "untreated,treated,chr1-1000-2000,Tmem26")):
            fb_ap = make_run_dir(scratch, "runtime_fallback_allpairs_" + label)
            seed_sc_inputs(fb_ap, ("g1",))
            fb_ap_bam = fb_ap / "results/genome_tracks/merged_bams/g1.bam"
            fb_ap_bam.parent.mkdir(parents=True, exist_ok=True)
            fb_ap_bam.write_bytes(b"FB_AP_SENTINEL")
            fb_ap_shell = with_runtime(
                shells["merge_sc_bams_sc_group_g1"], order, static_pairs)
            p = h.run_shell("merge_sc_bams_sc_group_g1", shell=fb_ap_shell,
                            expect=None, cwd=fb_ap)
            assert p.returncode != 0 and "overlap" in p.stderr, (
                label, p.stderr)
            assert fb_ap_bam.read_bytes() == b"FB_AP_SENTINEL", label
        # Mutation: old static-only helper call ignores runtime samples_list
        # and lets the runtime-added g1 collision overwrite the sentinel.
        rt_mut_dir = make_run_dir(scratch, "runtime_mutation_run", wf_src)
        seed_sc_inputs(rt_mut_dir, ("g1",))
        mut_sentinel = rt_mut_dir / "results/genome_tracks/merged_bams/g1.bam"
        mut_sentinel.parent.mkdir(parents=True, exist_ok=True)
        mut_sentinel.write_bytes(b"MUT_RT_SENTINEL")
        old_runtime_shell = with_runtime(
            shells["merge_sc_bams_sc_group_g1"],
            "untreated,treated,g1", static_pairs).replace(
                '--runtime-bulk-samples main.oxoflow "$all_samples" '
                '"$pair_ids"', "--bulk-samples main.oxoflow", 1)
        assert ('python3 scripts/export_config.py --runtime-bulk-samples '
                'main.oxoflow "$all_samples" "$pair_ids"'
                not in old_runtime_shell)
        p_mut = h.run_shell("merge_sc_bams_sc_group_g1",
                            shell=old_runtime_shell, expect=None,
                            cwd=rt_mut_dir)
        assert p_mut.returncode == 0, p_mut.stderr
        assert mut_sentinel.read_bytes() != b"MUT_RT_SENTINEL"

        # ---- ucsc hub shell: stale symlink cleanup + numeric trackDb ----
        gdir = scratch / "results/genome_tracks/bigWigs/mm10"
        gdir.mkdir(parents=True)
        (gdir / "ghost.bw").symlink_to("../ghost.bw")
        h.run_shell("ucsc_hub")
        assert not (gdir / "ghost.bw").is_symlink()
        links = {p.name for p in gdir.iterdir() if p.is_symlink()}
        assert links == {"g1.bw", "g2.bw", "treated.bw", "untreated.bw"}, links
        tdb = h.check_file("results/genome_tracks/bigWigs/mm10/trackDb.txt").read_text()
        for group, rgb in (("g1", "0,0,0"), ("g2", "0,0,0"),
                           ("treated", "0,255,255"), ("untreated", "128,0,128")):
            assert "track {}\n".format(group) in tdb
            assert "color {}\n".format(rgb) in tdb
        assert "chr1-1000-2000" not in tdb and len(re.findall(r"^track \S+$", tdb, re.M)) == 5

        # ---- plot_tracks opt-in execution (gene + region pair) ----
        h.reset_log()
        h.run_shell("plot_tracks_Tmem26")
        h.check_file("results/genome_tracks/tracks/Tmem26.pdf")
        plot_rec = [r for r in h.read_log() if r["tool"] == "gtracks"][-1]
        expected_bws = ["results/genome_tracks/bigWigs/{}.bw".format(g)
                        for g in ("g1", "g2", "treated", "untreated")]
        assert plot_rec["coords"] == "chr1:98000-103000", plot_rec
        assert plot_rec["bws"] == expected_bws, plot_rec["bws"]
        assert plot_rec["colors"] == ["#000000", "#000000", "#00FFFF", "#800080"]
        assert plot_rec["max"] == "10"
        assert plot_rec["gene_rows"] == "2" and plot_rec["genes_height"] == "2"
        assert plot_rec["x_axis"] == "bottom" and plot_rec["width"] == "20"

        h.reset_log()
        h.run_shell("plot_tracks_chr1-1000-2000")
        h.check_file("results/genome_tracks/tracks/chr1-1000-2000.pdf")
        plot_rec = [r for r in h.read_log() if r["tool"] == "gtracks"][-1]
        assert plot_rec["coords"] == "chr1:1000-2000"
        assert plot_rec["bws"] == expected_bws
        assert plot_rec["max"] is None
        assert plot_rec["gene_rows"] == "1"
        assert plot_rec["colors"] == ["#000000", "#000000", "#00FFFF", "#800080"]

        # plot failure injection + stale clearing + empty-output fail-closed
        stale_pdf = scratch / "results/genome_tracks/tracks/Tmem26.pdf"
        stale_pdf.write_bytes(b"%PDF-STALE")
        p = h.run_shell("plot_tracks_Tmem26", expect=None,
                        extra_env={"STUB_FAIL_TOOL": "gtracks"})
        assert p.returncode != 0 and not stale_pdf.exists()
        p = h.run_shell("plot_tracks_Tmem26", expect=None,
                        extra_env={"STUB_EMPTY_PLOT": "1"})
        assert p.returncode != 0 and not stale_pdf.exists()
        h.run_shell("plot_tracks_Tmem26")

        # mutation: reverting the workflow to config.samples_list must fail at runtime
        mut_wf = scratch / "mutated.oxoflow"
        wf_src = (ROOT / "main.oxoflow").read_text()
        mut_wf.write_text(wf_src.replace("config.samples_cohort", "config.samples_list")
                                .replace("config.sc_groups", "config.samples_list"))
        mut_proc = run([OXO, "debug", "mutated.oxoflow"], cwd=scratch)
        mut_shells = parse_debug(mut_proc.stdout + mut_proc.stderr)
        mut_shell = mut_shells["plot_tracks_Tmem26"]
        assert "chr1-1000-2000" in mut_shell
        p = h.run_shell("plot_tracks_Tmem26", shell=mut_shell, expect=None)
        assert p.returncode != 0, "mutated plot shell should fail"
        assert "missing/empty bigWig for track group" in p.stderr, p.stderr
        assert ("Tmem26" in p.stderr or "chr1-1000-2000" in p.stderr), p.stderr
        assert not (scratch / "results/genome_tracks/tracks/Tmem26.pdf").exists()
        h.run_shell("plot_tracks_Tmem26")

        # ---- make_bed + igv_report opt-in execution ----
        stale_bed = scratch / "results/genome_tracks/genes.bed"
        stale_bed.write_text("STALE\n")
        h.run_shell("make_bed")
        assert stale_bed.read_text() == (
            "chr1\t1000\t2000\tchr1-1000-2000\n"
            "chr1\t98000\t103000\tTmem26\n"
        ), repr(stale_bed.read_text())
        good_annot = scratch / "results/genome_tracks/genes_annotated.tsv"
        saved_annot = good_annot.read_bytes()
        # mixed valid + malformed row must fail instead of silently dropping it
        good_annot.write_bytes(saved_annot + b"chr1\t1\t2\n")
        p = h.run_shell("make_bed", expect=None)
        assert p.returncode != 0 and "malformed annotation row" in p.stderr, p.stderr
        assert not stale_bed.exists(), "stale BED survived malformed input"
        good_annot.write_bytes(saved_annot)
        h.run_shell("make_bed")

        h.reset_log()
        h.run_shell("igv_report")
        html_path = h.check_file("results/genome_tracks/igv-report.html")
        html = html_path.read_text()
        assert "<html>" in html and "Genes and genomic regions" in html
        assert ">Variants</label>" not in html
        rec = [r for r in h.read_log() if r["tool"] == "create_report"][-1]
        assert rec["genome"] == "mm10"
        assert rec["tracks"] == [
            "results/genome_tracks/merged_bams/{}.bam".format(g)
            for g in ("g1", "g2", "treated", "untreated")
        ], rec["tracks"]
        assert rec["bed"] == "results/genome_tracks/genes.bed"
        # failure after success: must fail and not expose stale HTML
        p = h.run_shell("igv_report", expect=None,
                        extra_env={"STUB_FAIL_TOOL": "create_report"})
        assert p.returncode != 0, "create_report failure was masked"
        assert not html_path.exists(), "stale igv-report.html survived failure"
        assert not (scratch / "results/genome_tracks/igv-report.html.tmp").exists()
        html_path.write_text("STALE_HTML<html>")
        p = h.run_shell("igv_report", expect=None,
                        extra_env={"STUB_CREATE_REPORT_EMPTY": "1"})
        assert p.returncode != 0 and not html_path.exists(), "empty report must fail closed"
        h.run_shell("igv_report")
        # mutation: the pre-fix unchecked command + stale removal resurrects masking
        mut = shells["igv_report"]
        mut = mut.replace("set -euo pipefail", ": # mutation: no strict mode")
        mut = re.sub(r'^rm -f "\$out" "\$out\.tmp"$', ": # mutation: keep stale",
                     mut, flags=re.M, count=1)
        mut = re.sub(r"if ! (create_report .*?); then\n.*?\nfi\n", r"\1\n",
                     mut, flags=re.S, count=1)
        assert 'if ! create_report' not in mut
        html_path.write_text("<!DOCTYPE html><html><body>STALE_MUT</body></html>")
        p = h.run_shell("igv_report", shell=mut, expect=None,
                        extra_env={"STUB_FAIL_TOOL": "create_report"})
        assert p.returncode == 0 and "STALE_MUT" in html_path.read_text(), (
            "igv mutation should mask create_report failure rc={} stderr={}\nshell:\n{}".format(
                p.returncode, p.stderr, mut))
        html_path.unlink()
        h.run_shell("igv_report")

        # ---- env_export opt-in execution (conda stub) ----
        h.reset_log()
        names = {
            "env_export_pygenometracks": "pygenometracks.yaml",
            "env_export_sinto": "sinto.yaml",
            "env_export_igv_reports": "igv_reports.yaml",
        }
        for inst, fname in names.items():
            out = scratch / "results/genome_tracks/envs" / fname
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text("STALE\n")
            h.run_shell(inst)
            assert "name:" in out.read_text() and out.stat().st_size > 0
        assert len([r for r in h.read_log() if r["tool"] == "conda"]) == 3
        for inst, fname in names.items():
            out = scratch / "results/genome_tracks/envs" / fname
            out.write_text("STALE\n")
            p = h.run_shell(inst, expect=None, extra_env={"STUB_FAIL_TOOL": "conda"})
            assert p.returncode != 0 and not out.exists()
            out.write_text("STALE\n")
            p = h.run_shell(inst, expect=None, extra_env={"STUB_CONDA_EMPTY": "1"})
            assert p.returncode != 0 and not out.exists()
            h.run_shell(inst)
            assert "name:" in out.read_text()

        print("== executed rule-shell suite PASS")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except AssertionError as exc:
        print("FAIL: {}".format(exc), file=sys.stderr)
        sys.exit(1)
