#!/usr/bin/env python3
"""Real-engine checks for external --workdir source linking and runtime
--samples overrides.

Runs a temporary system-environment copy of the workflow (conda
[rules.environment] blocks removed; deterministic stub tools on PATH) with
the real oxo-flow engine. Verifies:
  - targeted sc rules link main.oxoflow + scripts/export_config.py in fresh
    external workdirs (and representative script rules work there);
  - runtime --samples sheets/filters (+@sheet, @sheet, comma, filters,
    ready) are reconciled by the collision guard, with seeded sentinels
    preserved on collision/ambiguity and normal non-collision overrides
    executing successfully;
  - mutations (removing the declared script input or reverting to the old
    static-only helper call) are detected.
"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OXO = os.environ.get("OXO", "oxo-flow")
ENV_BLOCK_RE = re.compile(
    r"\n\[rules\.environment\]\nconda = \"[^\"]+\"\n")


def _stub_source():
    spec = importlib.util.spec_from_file_location(
        "gt_run_rules_for_stub", ROOT / "test" / "run_rules.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.STUB_SOURCE


STUB_SOURCE = _stub_source()


def make_stubs(base):
    bindir = base / "bin"
    bindir.mkdir(parents=True)
    stub = bindir / "stub_tool.py"
    stub.write_text(STUB_SOURCE)
    stub.chmod(0o755)
    for tool in ("samtools", "bamCoverage", "gtracks", "create_report",
                 "sinto", "conda"):
        (bindir / tool).symlink_to(stub)
    return bindir


def make_workflow_copy(base, mutate=None):
    wf_dir = base / "workflow"
    shutil.copytree(
        ROOT, wf_dir,
        ignore=shutil.ignore_patterns(
            ".git", "results", ".oxo-flow", "logs", "__pycache__", "*.pyc"))
    main = wf_dir / "main.oxoflow"
    text = ENV_BLOCK_RE.sub("\n", main.read_text())
    if mutate is not None:
        text = mutate(text)
    main.write_text(text)
    return wf_dir, main


def run_engine(base, wf_dir, main, target, extra_args, bindir, workdir):
    env = os.environ.copy()
    env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
    env["STUB_LOG"] = str(base / "stub.log")
    cmd = [OXO, "run", str(main), "-d", str(workdir),
           "--skip-env-setup", "--rerun", "--no-report-snapshot"]
    if target is not None:
        cmd += ["-t", target]
    cmd += extra_args
    return subprocess.run(cmd, capture_output=True, text=True, env=env,
                          cwd=str(wf_dir))


def write_sheet(base, name, content):
    path = base / name
    path.write_bytes(content)
    return path


def scenario_base(prefix):
    return tempfile.TemporaryDirectory(prefix=prefix)


def test_external_target_sc_rules():
    for target in ("merge_sc_bams", "coverage_sc",
                   "coverage_sc_sc_group_g1"):
        with scenario_base("gt-ext-sc-") as td:
            base = Path(td)
            wf_dir, main = make_workflow_copy(base)
            bindir = make_stubs(base)
            wd = base / "wd"
            wd.mkdir()
            p = run_engine(base, wf_dir, main, target, [], bindir, wd)
            out = p.stdout + p.stderr
            assert p.returncode == 0, (
                "{} failed:\n{}".format(target, out[-2500:]))
            assert "were NOT linked" not in out, (
                "{} left workflow scripts unlinked:\n{}".format(
                    target, out[-1500:]))
            assert (wd / "main.oxoflow").exists(), target
            assert (wd / "scripts" / "export_config.py").exists(), (
                target, sorted(str(x.relative_to(wd)) for x in wd.rglob("*")))
            if target == "merge_sc_bams":
                for g in ("g1", "g2"):
                    pth = wd / ("results/genome_tracks/merged_bams/"
                                "{}.bam".format(g))
                    assert pth.is_file() and pth.stat().st_size > 0, pth
                    assert (wd / ("results/genome_tracks/merged_bams/"
                                  "{}.bam.bai".format(g))).is_file()
            else:
                expected_groups = (("g1",) if target.endswith("_g1")
                                   else ("g1", "g2"))
                for g in expected_groups:
                    bw = wd / ("results/genome_tracks/bigWigs/{}.bw".format(g))
                    assert bw.is_file(), bw
                    assert bw.read_bytes()[:4] == b"\x26\xfc\x8f\x88", g


def test_external_representative_script_rules():
    with scenario_base("gt-ext-rep-") as td:
        base = Path(td)
        wf_dir, main = make_workflow_copy(base)
        bindir = make_stubs(base)
        wd = base / "wd"
        wd.mkdir()
        p = run_engine(base, wf_dir, main, "config_export", [], bindir, wd)
        out = p.stdout + p.stderr
        assert p.returncode == 0, out[-2000:]
        assert "were NOT linked" not in out, out[-1500:]
        exported = wd / ("results/genome_tracks/configs/"
                         "myData_config.yaml")
        assert exported.is_file() and '"project_name": "myData"' in (
            exported.read_text())
        assert (wd / "scripts" / "export_config.py").exists()
    with scenario_base("gt-ext-ann-") as td:
        base = Path(td)
        wf_dir, main = make_workflow_copy(base)
        bindir = make_stubs(base)
        wd = base / "wd"
        wd.mkdir()
        p = run_engine(base, wf_dir, main, "annotate_genes", [], bindir, wd)
        out = p.stdout + p.stderr
        assert p.returncode == 0, out[-2000:]
        assert "were NOT linked" not in out, out[-1500:]
        annot = wd / "results/genome_tracks/genes_annotated.tsv"
        assert annot.is_file() and annot.read_text() == (
            "chr1-1000-2000\tchr1\t1000\t2000\t1\t0\n"
            "Tmem26\tchr1\t98000\t103000\t2\t10\n")
        assert (wd / "scripts" / "annotate_genes.py").exists()
    with scenario_base("gt-ext-ucsc-") as td:
        base = Path(td)
        wf_dir, main = make_workflow_copy(base)
        bindir = make_stubs(base)
        wd = base / "wd"
        wd.mkdir()
        p = run_engine(base, wf_dir, main, "ucsc_hub", [], bindir, wd)
        out = p.stdout + p.stderr
        assert p.returncode == 0, out[-2000:]
        assert "were NOT linked" not in out, out[-1500:]
        for rel in ("results/genome_tracks/bigWigs/hub.txt",
                    "results/genome_tracks/bigWigs/genomes.txt",
                    "results/genome_tracks/bigWigs/mm10/trackDb.txt"):
            assert (wd / rel).is_file(), rel
        assert (wd / "scripts" / "ucsc_hub.py").exists()


def test_external_script_input_mutation_detected():
    def mutate(text):
        text = text.replace(
            'input = ["main.oxoflow", "scripts/export_config.py"]',
            'input = ["main.oxoflow"]')
        return text.replace(
            'input = ["{config.result_path}/genome_tracks/merged_bams/'
            '{sc_group}.bam", "main.oxoflow", "scripts/export_config.py"]',
            'input = ["{config.result_path}/genome_tracks/merged_bams/'
            '{sc_group}.bam", "main.oxoflow"]')

    with scenario_base("gt-ext-mut-") as td:
        base = Path(td)
        wf_dir, main = make_workflow_copy(base, mutate)
        bindir = make_stubs(base)
        wd = base / "wd"
        wd.mkdir()
        p = run_engine(base, wf_dir, main, "merge_sc_bams", [], bindir, wd)
        out = p.stdout + p.stderr
        assert p.returncode != 0, out[-1500:]
        assert "both required" in out, out[-1500:]
        assert not (wd / "scripts" / "export_config.py").exists()


def _seed_sentinels(wd):
    bam = wd / "results/genome_tracks/merged_bams/g1.bam"
    bai = wd / "results/genome_tracks/merged_bams/g1.bam.bai"
    bw = wd / "results/genome_tracks/bigWigs/g1.bw"
    bam.parent.mkdir(parents=True, exist_ok=True)
    bw.parent.mkdir(parents=True, exist_ok=True)
    bam.write_bytes(b"BULK_BAM_SENTINEL")
    bai.write_bytes(b"BULK_BAI_SENTINEL")
    bw.write_bytes(b"BULK_BW_SENTINEL")
    return bam, bai, bw


def _assert_sentinel_preserved(path, content, label=""):
    """The engine may move a pre-existing declared output aside as
    <name>.oxo-failed when the rule fails; the sentinel content must remain
    intact and must not be overwritten with tool output."""
    if path.exists():
        assert path.read_bytes() == content, (
            "{} sentinel overwritten: {}".format(label, path))
        return
    aside = path.with_name(path.name + ".oxo-failed")
    assert aside.is_file() and aside.read_bytes() == content, (
        "{} sentinel lost (no {} or {})".format(label, path, aside))


def test_runtime_samples_sheet_collision_preserves_sentinels():
    for target in ("merge_sc_bams", "coverage_sc", "merge_bams"):
        with scenario_base("gt-rt-collide-") as td:
            base = Path(td)
            wf_dir, main = make_workflow_copy(base)
            bindir = make_stubs(base)
            sheet = write_sheet(
                base, "sheet_g1.tsv", b"name\tsamples\nextra\tg1\n")
            wd = base / "wd"
            wd.mkdir()
            bam, bai, bw = _seed_sentinels(wd)
            p = run_engine(base, wf_dir, main, target,
                           ["--samples=+@" + str(sheet)], bindir, wd)
            out = p.stdout + p.stderr
            assert p.returncode != 0, (
                "{} accepted runtime g1 collision:\n{}".format(
                    target, out[-2000:]))
            assert ("collides with a bulk group" in out
                    or "collides with a single-cell group" in out), (
                out[-1500:])
            assert "g1" in out, out[-1500:]
            _assert_sentinel_preserved(bam, b"BULK_BAM_SENTINEL", target)
            _assert_sentinel_preserved(bai, b"BULK_BAI_SENTINEL", target)
            _assert_sentinel_preserved(bw, b"BULK_BW_SENTINEL", target)


def test_runtime_normal_overrides_behave_correctly():
    forms = [
        ("sheet-append", lambda base: [
            "--samples=+@" + str(write_sheet(
                base, "sheet_x.tsv", b"name\tsamples\nextra\tx1\n"))]),
        ("sheet-separate-arg", lambda base: [
            "--samples",
            "+@" + str(write_sheet(
                base, "sheet_sep.tsv", b"name\tsamples\nextra\tx1\n"))]),
        ("comma-sheet-filter", lambda base: [
            "--samples=+@" + str(write_sheet(
                base, "sheet_comma.tsv", b"name\tsamples\nextra\tx1\n"))
            + ",treated"]),
        ("explicit-filter", lambda base: ["--samples=untreated"]),
        ("ready-filter", lambda base: ["--samples=ready"]),
        ("replace-sheet", lambda base: [
            "--samples=@" + str(write_sheet(
                base, "repl.tsv",
                b"name\tsamples\ncohort\tuntreated,treated\nextra\tx1\n"))]),
    ]
    for label, args_for in forms:
        with scenario_base("gt-rt-ok-" + label[:8] + "-") as td:
            base = Path(td)
            wf_dir, main = make_workflow_copy(base)
            bindir = make_stubs(base)
            wd = base / "wd"
            wd.mkdir()
            p = run_engine(base, wf_dir, main, "merge_sc_bams",
                           args_for(base), bindir, wd)
            out = p.stdout + p.stderr
            assert p.returncode == 0, (
                "{} failed:\n{}".format(label, out[-2500:]))
            assert "0 failed" in out, label
            for g in ("g1", "g2"):
                pth = wd / ("results/genome_tracks/merged_bams/"
                            "{}.bam".format(g))
                assert pth.is_file() and pth.stat().st_size > 0, (
                    label, pth)


def test_runtime_unverifiable_and_pair_ambiguity_fail_closed():
    with scenario_base("gt-rt-tmem-") as td:
        base = Path(td)
        wf_dir, main = make_workflow_copy(base)
        bindir = make_stubs(base)
        sheet = write_sheet(
            base, "sheet_tmem.tsv",
            b"name\tsamples\nextra\tTmem26\n")
        wd = base / "wd"
        wd.mkdir()
        bam, bai, bw = _seed_sentinels(wd)
        p = run_engine(base, wf_dir, main, "merge_sc_bams",
                       ["--samples=+@" + str(sheet)], bindir, wd)
        out = p.stdout + p.stderr
        assert p.returncode != 0, out[-2000:]
        assert "overlap" in out and "cannot distinguish" in out, out[-1500:]
        _assert_sentinel_preserved(bam, b"BULK_BAM_SENTINEL", "pair-ambiguity")
        _assert_sentinel_preserved(bai, b"BULK_BAI_SENTINEL", "pair-ambiguity")
        _assert_sentinel_preserved(bw, b"BULK_BW_SENTINEL", "pair-ambiguity")
    # Plain file without '@', missing sheets, and pair filters are rejected by
    # the engine before any sc rule can delete outputs.
    for label, args_for in [
            ("plain-file", lambda base: [
                "--samples=" + str(write_sheet(
                    base, "plain.tsv", b"name\tsamples\nextra\tx1\n"))]),
            ("missing-sheet", lambda base: ["--samples=+@nope.tsv"]),
            ("pair-filter", lambda base: ["--samples=Tmem26"])]:
        with scenario_base("gt-rt-bad-" + label[:8] + "-") as td:
            base = Path(td)
            wf_dir, main = make_workflow_copy(base)
            bindir = make_stubs(base)
            wd = base / "wd"
            wd.mkdir()
            bam, bai, bw = _seed_sentinels(wd)
            p = run_engine(base, wf_dir, main, "merge_sc_bams",
                           args_for(base), bindir, wd)
            out = p.stdout + p.stderr
            assert p.returncode != 0, (
                "{} unexpectedly succeeded:\n{}".format(label, out[-2000:]))
            _assert_sentinel_preserved(bam, b"BULK_BAM_SENTINEL", label)
            _assert_sentinel_preserved(bai, b"BULK_BAI_SENTINEL", label)
            _assert_sentinel_preserved(bw, b"BULK_BW_SENTINEL", label)


def test_full_run_runtime_sheet_collision_and_normal_override():
    with scenario_base("gt-full-collide-") as td:
        base = Path(td)
        wf_dir, main = make_workflow_copy(base)
        g1_dir = wf_dir / "test/fixtures/bams/g1"
        g1_dir.mkdir(parents=True)
        (g1_dir / "extra.bam").write_bytes(b"EXTRA_BAM")
        bindir = make_stubs(base)
        sheet = write_sheet(
            base, "sheet_g1.tsv", b"name\tsamples\nextra\tg1\n")
        wd = base / "wd"
        wd.mkdir()
        bam, bai, bw = _seed_sentinels(wd)
        p = run_engine(base, wf_dir, main, None,
                       ["--samples=+@" + str(sheet)], bindir, wd)
        out = p.stdout + p.stderr
        assert p.returncode != 0, out[-2000:]
        assert ("collides with a single-cell group" in out
                or "collides with a bulk group" in out), out[-1500:]
        _assert_sentinel_preserved(bam, b"BULK_BAM_SENTINEL", "full-collide")
        _assert_sentinel_preserved(bai, b"BULK_BAI_SENTINEL", "full-collide")
        _assert_sentinel_preserved(bw, b"BULK_BW_SENTINEL", "full-collide")
    with scenario_base("gt-full-ok-") as td:
        base = Path(td)
        wf_dir, main = make_workflow_copy(base)
        x1_dir = wf_dir / "test/fixtures/bams/x1"
        x1_dir.mkdir(parents=True)
        (x1_dir / "extra.bam").write_bytes(b"EXTRA_BAM")
        bindir = make_stubs(base)
        sheet = write_sheet(
            base, "sheet_x1.tsv", b"name\tsamples\nextra\tx1\n")
        wd = base / "wd"
        wd.mkdir()
        p = run_engine(base, wf_dir, main, None,
                       ["--samples=+@" + str(sheet)], bindir, wd)
        out = p.stdout + p.stderr
        assert p.returncode == 0, out[-2500:]
        assert "0 failed" in out, out[-1500:]
        for rel in ("results/genome_tracks/merged_bams/x1.bam",
                    "results/genome_tracks/bigWigs/x1.bw",
                    "results/genome_tracks/merged_bams/g1.bam",
                    "results/genome_tracks/bigWigs/g1.bw"):
            pth = wd / rel
            assert pth.is_file() and pth.stat().st_size > 0, (rel, pth)


def _strip_validation_dependency(text):
    return text.replace(
        'depends_on = ["validate_bulk_samples"]\n', "").replace(
        'depends_on = ["split_sc_bam", "validate_bulk_samples"]',
        'depends_on = ["split_sc_bam"]').replace(
        'depends_on = ["merge_sc_bams", "validate_bulk_samples"]',
        'depends_on = ["merge_sc_bams"]')


def test_bulk_guard_mutation_detected():
    def mutate(text):
        text = _strip_validation_dependency(text)
        return text.replace(
            "python3 scripts/export_config.py --sc-group-names main.oxoflow",
            "python3 -c 'print(\"\")'")

    with scenario_base("gt-bulk-mut-") as td:
        base = Path(td)
        wf_dir, main = make_workflow_copy(base, mutate)
        extra_dir = wf_dir / "test/fixtures/bams/g1"
        extra_dir.mkdir(parents=True)
        (extra_dir / "extra.bam").write_bytes(b"EXTRA_BAM")
        bindir = make_stubs(base)
        sheet = write_sheet(
            base, "sheet_g1.tsv", b"name\tsamples\nextra\tg1\n")
        wd = base / "wd"
        wd.mkdir()
        bam, bai, bw = _seed_sentinels(wd)
        p = run_engine(base, wf_dir, main, "merge_bams",
                       ["--samples=+@" + str(sheet)], bindir, wd)
        out = p.stdout + p.stderr
        assert p.returncode == 0, (
            "bulk guard mutation unexpectedly failed:\n" + out[-2000:])
        assert bam.read_bytes() != b"BULK_BAM_SENTINEL"
        assert bam.read_bytes().startswith(b"BAMSTUB\n")


def test_runtime_guard_mutation_old_static_helper_detected():
    def mutate(text):
        text = _strip_validation_dependency(text)
        return text.replace(
            'python3 scripts/export_config.py --runtime-bulk-samples '
            'main.oxoflow "$all_samples" "$pair_ids"',
            "python3 scripts/export_config.py --bulk-samples main.oxoflow")

    with scenario_base("gt-rt-mut-") as td:
        base = Path(td)
        wf_dir, main = make_workflow_copy(base, mutate)
        bindir = make_stubs(base)
        sheet = write_sheet(
            base, "sheet_g1.tsv", b"name\tsamples\nextra\tg1\n")
        wd = base / "wd"
        wd.mkdir()
        bam, bai, bw = _seed_sentinels(wd)
        p = run_engine(base, wf_dir, main, "merge_sc_bams",
                       ["--samples=+@" + str(sheet)], bindir, wd)
        out = p.stdout + p.stderr
        assert p.returncode == 0, (
            "old static helper mutation unexpectedly failed:\n"
            + out[-2000:])
        assert bam.read_bytes() != b"BULK_BAM_SENTINEL"
        assert bam.read_bytes().startswith(b"BAMSTUB\n")


def _seed_pair_sentinels(wd, names):
    seeded = []
    for name in names:
        bam = wd / "results/genome_tracks/merged_bams/{}.bam".format(name)
        bai = wd / "results/genome_tracks/merged_bams/{}.bam.bai".format(name)
        bw = wd / "results/genome_tracks/bigWigs/{}.bw".format(name)
        bam.parent.mkdir(parents=True, exist_ok=True)
        bw.parent.mkdir(parents=True, exist_ok=True)
        bam.write_bytes(("PAIR_BAM_SENTINEL_" + name).encode())
        bai.write_bytes(("PAIR_BAI_SENTINEL_" + name).encode())
        bw.write_bytes(("PAIR_BW_SENTINEL_" + name).encode())
        seeded.extend([
            (bam, ("PAIR_BAM_SENTINEL_" + name).encode()),
            (bai, ("PAIR_BAI_SENTINEL_" + name).encode()),
            (bw, ("PAIR_BW_SENTINEL_" + name).encode())])
    return seeded


def test_runtime_all_pair_sheet_fails_closed():
    pair_ids = ("Tmem26", "chr1-1000-2000")
    orders = (
        ("sheet-order", "Tmem26,chr1-1000-2000"),
        ("decl-order", "chr1-1000-2000,Tmem26"),
    )
    for label, order in orders:
        for target in (None, "merge_sc_bams", "coverage_sc"):
            with scenario_base("gt-allpairs-" + label[:4] + "-") as td:
                base = Path(td)
                wf_dir, main = make_workflow_copy(base)
                for pair_id in pair_ids:
                    extra = wf_dir / "test/fixtures/bams" / pair_id
                    extra.mkdir(parents=True)
                    (extra / "extra.bam").write_bytes(b"PAIR_BAM_FIXTURE")
                bindir = make_stubs(base)
                sheet = write_sheet(
                    base, "sheet_allpairs.tsv",
                    ("name\tsamples\nextra\t" + order + "\n").encode())
                wd = base / "wd"
                wd.mkdir()
                seeded = _seed_pair_sentinels(wd, pair_ids)
                p = run_engine(base, wf_dir, main, target,
                               ["--samples=+@" + str(sheet)], bindir, wd)
                out = p.stdout + p.stderr
                assert p.returncode != 0, (
                    "{} / {} accepted all-pair sheet:\n{}".format(
                        label, target, out[-2500:]))
                assert "configured pair ID" in out, (label, target, out[-1500:])
                assert ("overlap" in out
                        or "cannot distinguish" in out), (
                    label, target, out[-1500:])
                for path, content in seeded:
                    _assert_sentinel_preserved(
                        path, content, "{}/{}".format(label, target))
    # With no pre-existing pair outputs, a full run must not create any
    # pair-ID bulk BAM/bigWig (or engine-failed artifact) at all.
    with scenario_base("gt-allpairs-nofiles-") as td:
        base = Path(td)
        wf_dir, main = make_workflow_copy(base)
        for pair_id in pair_ids:
            extra = wf_dir / "test/fixtures/bams" / pair_id
            extra.mkdir(parents=True)
            (extra / "extra.bam").write_bytes(b"PAIR_BAM_FIXTURE")
        bindir = make_stubs(base)
        sheet = write_sheet(
            base, "sheet_allpairs.tsv",
            b"name\tsamples\nextra\tTmem26,chr1-1000-2000\n")
        wd = base / "wd"
        wd.mkdir()
        p = run_engine(base, wf_dir, main, None,
                       ["--samples=+@" + str(sheet)], bindir, wd)
        out = p.stdout + p.stderr
        assert p.returncode != 0, out[-2500:]
        assert "configured pair ID" in out, out[-1500:]
        for pair_id in pair_ids:
            for rel in (
                    "results/genome_tracks/merged_bams/{}.bam".format(pair_id),
                    "results/genome_tracks/bigWigs/{}.bw".format(pair_id)):
                path = wd / rel
                assert not path.exists(), rel
                assert not path.with_name(path.name + ".oxo-failed").exists(), rel


def test_targeted_sc_pair_group_overwrite_fails_closed():
    def mutate_workflow(text):
        text = text.replace(
            'sc_groups = "g1,g2"', 'sc_groups = "Tmem26,g2"')
        return text.replace(
            'values = ["g1", "g2"]', 'values = ["Tmem26", "g2"]')

    for strip_validation in (False, True):
        for target in ("merge_sc_bams", "coverage_sc"):
            def mutate(text, strip=strip_validation):
                text = mutate_workflow(text)
                return (_strip_validation_dependency(text)
                        if strip else text)
            with scenario_base("gt-sc-pairgroup-") as td:
                base = Path(td)
                wf_dir, main = make_workflow_copy(base, mutate)
                bindir = make_stubs(base)
                wd = base / "wd"
                wd.mkdir()
                seeded = _seed_pair_sentinels(wd, ("Tmem26",))
                p = run_engine(base, wf_dir, main, target, [], bindir, wd)
                out = p.stdout + p.stderr
                assert p.returncode != 0, (
                    "targeted {} accepted sc_group==pair ID (validation "
                    "stripped={}):\n{}".format(
                        target, strip_validation, out[-2500:]))
                assert ("configured pair ID" in out
                        or "collides with a [[pairs]] pair_id" in out), (
                    target, strip_validation, out[-1500:])
                for path, content in seeded:
                    _assert_sentinel_preserved(
                        path, content,
                        "sc-pairgroup/{}/{}".format(target, strip_validation))


def test_plan_instances_unchanged_without_runtime_overrides():
    with scenario_base("gt-plan-") as td:
        base = Path(td)
        wf_dir, main = make_workflow_copy(base)
        bindir = make_stubs(base)
        env = os.environ.copy()
        env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
        p = subprocess.run(
            [OXO, "dry-run", str(main)],
            capture_output=True, text=True, env=env, cwd=str(wf_dir))
        out = p.stdout + p.stderr
        assert p.returncode == 0, out[-2000:]
        for inst in ("validate_bulk_samples_cohort_untreated",
                     "validate_bulk_samples_cohort_treated",
                     "merge_bams_cohort_untreated", "merge_bams_cohort_treated",
                     "coverage_cohort_untreated", "coverage_cohort_treated",
                     "merge_sc_bams_sc_group_g1", "coverage_sc_sc_group_g1",
                     "plot_tracks_Tmem26", "ucsc_hub", "config_export",
                     "annotate_genes"):
            assert inst in out, inst
        assert "merge_bams_extra" not in out
        assert "validate_bulk_samples_extra" not in out


def main():
    tests = [
        test_external_target_sc_rules,
        test_external_representative_script_rules,
        test_external_script_input_mutation_detected,
        test_runtime_samples_sheet_collision_preserves_sentinels,
        test_runtime_normal_overrides_behave_correctly,
        test_runtime_unverifiable_and_pair_ambiguity_fail_closed,
        test_full_run_runtime_sheet_collision_and_normal_override,
        test_bulk_guard_mutation_detected,
        test_runtime_guard_mutation_old_static_helper_detected,
        test_runtime_all_pair_sheet_fails_closed,
        test_targeted_sc_pair_group_overwrite_fails_closed,
        test_plan_instances_unchanged_without_runtime_overrides,
    ]
    for test in tests:
        test()
        print("ok", test.__name__)
    print("PASS: real-engine workdir/samples checks")


if __name__ == "__main__":
    try:
        main()
    except AssertionError as exc:
        print("FAIL: {}".format(exc), file=sys.stderr)
        sys.exit(1)
