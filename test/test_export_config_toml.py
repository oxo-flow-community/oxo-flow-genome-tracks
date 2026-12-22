#!/usr/bin/env python3
"""Differential, fail-closed and mutation tests for export_config.py's
embedded TOML reader (Python 3.8-3.10 fallback path).

Runs against the local tomllib (Python 3.11+) and, when a real pre-3.11
interpreter without tomllib is available (e.g. /usr/bin/python3 3.9 on macOS
or python3.8/3.10 elsewhere), executes the script under that interpreter too.
"""
import importlib.util
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    sys.exit("test/test_export_config_toml.py needs Python 3.11+ (stdlib "
             "tomllib) as its differential reference; the workflow helpers "
             "themselves support Python 3.8+ - see README 'Test'.")
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "export_config.py"
PY = sys.executable

VALID_TOML_CASES = {
    "array_of_tables": (
        '[workflow]\nname = "w"\n'
        '[[config.items]]\nname = "x"\nvalue = 1\n'
        '[[config.items]]\nname = "y"\nvalues = [1, 2]\n'
    ),
    "array_of_tables_subtable": (
        '[[config.items]]\nname = "x"\n[config.items.meta]\nk = 1\n'
        '[[config.items]]\nname = "y"\n[config.items.meta]\nk = 2\n'
    ),
    "array_of_tables_then_parent_table": (
        '[[config.items]]\nname = "x"\n[config]\na = 1\n'
    ),
    "quoted_header": '["config"]\na = 1\n',
    "literal_quoted_header": "['config']\na = 1\n",
    "quoted_dotted_table": '[config."sub.key"]\na = 1\n',
    "quoted_dotted_literal": "[config.'sub.key']\na = 1\n",
    "dotted_key": '[config]\na.b = 1\na.c = 2\n"x.y".z = 3\n',
    "inline_tables": (
        '[config]\na = { x = 1, y = "z", nested = { k = [1, 2] } }\nb = {}\n'
    ),
    "inline_table_dotted": '[config]\nobj = { a.b = 1, a.c = 2 }\n',
    "multiline_strings": (
        '[config]\na = """\nhello\nworld"""\n'
        "b = '''raw\nline'''\n"
        'c = """x""""\n'
        "d = '''y''''\n"
    ),
    "escapes": (
        '[config]\na = "\\b\\t\\n\\f\\r\\"\\\\\\u00e9\\U0001F600"\n'
        "b = 'single # not comment'\n"
    ),
    "numbers": (
        "[config]\na = 42\nb = +17\nc = -3\nd = 1_000\ne = 0\n"
        "f = 0.25\ng = +1e6\nh = 1_0.0_1e1_0\ni = 0xdead_beef\n"
        "j = 0o755\nk = 0b1101_0110\nl = inf\nm = -inf\nn = nan\n"
    ),
    "booleans_arrays": (
        '[config]\na = true\nb = false\nc = [1, "x", [2, 3], { k = 1 },]\n'
    ),
    "comments_crlf": (
        '[workflow]\r\nname = "w"\r\n[config] # header comment\r\n'
        'a = "hash # not comment" # comment\r\n'
        "b = [\r\n  1, # one\r\n  2,\r\n]\r\n"
    ),
    "empty_config_absent": '[workflow]\nname = "w"\n',
    "root_array_config": '[[config]]\nname = "a"\n[[config]]\nname = "b"\n',
    "super_table_after_sub": '[config.a.b]\nc = 1\n[config]\nd = 2\n',
    "empty_quoted_key": '[config]\n"" = 1\n',
    "unicode_key_value": '[config]\n"ключ" = "значение"\n',
    "quoted_key_equivalence": (
        '[config]\n"a" = 1\n\'b\' = 2\nc."d.e" = 3\n'
    ),
    "table_reopen_siblings": (
        '[config]\na = 1\n[config.sub]\nb = 2\n[config.other]\nc = 3\n'
    ),
}

DATE_TOML_CASES = {
    "offset_datetime": '[config]\na = 1979-05-27T07:32:00Z\n',
    "offset_datetime_space": '[config]\na = 1979-05-27 07:32:00+07:30\n',
    "offset_datetime_frac": (
        '[config]\na = 1979-05-27T00:32:00.999999999-07:00\n'
    ),
    "local_datetime": '[config]\na = 1979-05-27T07:32:00\n',
    "local_date": '[config]\na = 1979-05-27\n',
    "local_time": '[config]\na = 07:32:00.5\n',
}

INVALID_TOML_CASES = {
    "duplicate_key": "[config]\na = 1\na = 2\n",
    "duplicate_quoted_key": '[config]\na = 1\n"a" = 2\n',
    "duplicate_table": "[config]\na = 1\n[config]\nb = 2\n",
    "table_vs_array_table": (
        "[[config.items]]\nname = 'x'\n[config.items]\ny = 1\n"
    ),
    "array_table_vs_table": (
        "[config.items]\nname = 'x'\n[[config.items]]\nname = 'y'\n"
    ),
    "array_table_dup_key": (
        '[[config.items]]\nname = "x"\nname = "y"\n'
    ),
    "dotted_scalar_conflict": "[config]\na = 1\na.b = 2\n",
    "scalar_dotted_conflict": "[config]\na.b = 1\na = 2\n",
    "dotted_then_table": "[config]\na.b = 1\n[config.a]\nc = 2\n",
    "array_table_key_frozen": (
        "[config]\nitems = []\n[[config.items]]\nname = 'x'\n"
    ),
    "bad_underscore_double": "[config]\na = 1__0\n",
    "bad_underscore_after_dot": "[config]\na = 1_.5\n",
    "bad_underscore_before_dot": "[config]\na = 1._5\n",
    "bad_underscore_leading": "[config]\na = _1\n",
    "bad_underscore_trailing": "[config]\na = 1_\n",
    "bad_underscore_hex": "[config]\na = 0x_1\n",
    "bad_underscore_exp": "[config]\na = 1e_5\n",
    "leading_zero_int": "[config]\na = 01\n",
    "leading_zero_float": "[config]\na = 01.5\n",
    "leading_zero_underscore": "[config]\na = 0_0\n",
    "bad_float_trailing_dot": "[config]\na = 1.\n",
    "bad_float_leading_dot": "[config]\na = .5\n",
    "bad_exponent": "[config]\na = 1e\n",
    "bad_escape_slash": '[config]\na = "\\/"\n',
    "bad_escape_e": '[config]\na = "\\e"\n',
    "bad_surrogate_escape": '[config]\na = "\\uD800"\n',
    "bad_unicode_range": '[config]\na = "\\U00110000"\n',
    "bad_unicode_digits": '[config]\na = "\\u12"\n',
    "raw_control_string": '[config]\na = "x\x01y"\n',
    "unterminated_string": '[config]\na = "x\n',
    "multiline_bad_escape_space": '[config]\na = """x\\  y"""\n',
    "inline_table_duplicate": "[config]\na = { x = 1, x = 2 }\n",
    "inline_table_conflict": "[config]\na = { x = 1, x.y = 2 }\n",
    "inline_table_trailing_comma": "[config]\na = { x = 1, }\n",
    "inline_table_newline": "[config]\na = { x = 1,\n y = 2 }\n",
    "array_missing_comma": "[config]\na = [1 2]\n",
    "array_double_comma": "[config]\na = [1,,2]\n",
    "array_unclosed": "[config]\na = [1, 2\n",
    "malformed_value": "[config]\nbad = @nope\n",
    "malformed_header": "[config\n",
    "header_trailing_junk": "[config] x\n",
    "bare_key_unicode": "[config]\na\u00e9 = 1\n",
    "invalid_date": "[config]\na = 2020-02-30\n",
    "invalid_time": "[config]\na = 25:00:00\n",
    "invalid_timezone": "[config]\na = 2020-01-01T00:00:00+24:00\n",
    "statement_no_newline": "[config]\na = 1 b = 2\n",
    "lone_cr_line_endings": "[config]\na = 1\rb = 2\r",
    "lone_cr_in_comment": "[config]\na = 1 # c\rb = 2\r",
    "bare_cr_multiline_literal": "a = '''x\ry'''\n",
    "bare_cr_multiline_basic": 'a = """x\ry"""\n',
    "bom_prefix": "\ufeff[config]\na = 1\n",
}


def _values_equal(left, right):
    if isinstance(left, float) and isinstance(right, float):
        if math.isnan(left) and math.isnan(right):
            return True
    if isinstance(left, dict) and isinstance(right, dict):
        return (set(left) == set(right)
                and all(_values_equal(left[k], right[k]) for k in left))
    if isinstance(left, list) and isinstance(right, list):
        return (len(left) == len(right)
                and all(_values_equal(a, b) for a, b in zip(left, right)))
    return left == right


def _load_module_from_source(source, name):
    namespace = {"__name__": name}
    exec(compile(source, "<" + name + ">", "exec"), namespace)
    return namespace


def _load_export_module():
    spec = importlib.util.spec_from_file_location("export_config_diff", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _find_pre311_python():
    candidates = []
    env_py = os.environ.get("PRE311_PYTHON")
    if env_py:
        candidates.append(env_py)
    for name in ("python3.8", "python3.9", "python3.10", "/usr/bin/python3"):
        if os.sep in name:
            if os.path.exists(name):
                candidates.append(name)
        else:
            found = shutil.which(name)
            if found:
                candidates.append(found)
    probe = (
        "import sys, importlib.util; "
        "sys.exit(0 if sys.version_info < (3, 11) and "
        "importlib.util.find_spec('tomllib') is None else 1)"
    )
    for candidate in candidates:
        try:
            proc = subprocess.run([candidate, "-c", probe],
                                  capture_output=True)
        except OSError:
            continue
        if proc.returncode == 0:
            return candidate
    return None


def differential_check(parse_config):
    """Assert parse_config matches tomllib on every valid case and rejects
    every invalid case with ValueError (differential fail-closed check)."""
    cases = dict(VALID_TOML_CASES)
    cases.update(DATE_TOML_CASES)
    for name, text in cases.items():
        expected = tomllib.loads(text).get("config", {})
        try:
            actual = parse_config(text)
        except Exception as exc:  # noqa: BLE001 - report any parser failure
            raise AssertionError(
                "{}: fallback raised {!r}".format(name, exc)) from exc
        if not _values_equal(actual, expected):
            raise AssertionError(
                "{}: fallback {!r} != tomllib {!r}".format(
                    name, actual, expected))
    for name, text in INVALID_TOML_CASES.items():
        try:
            tomllib.loads(text)
        except ValueError:
            pass
        else:
            raise AssertionError(
                "{}: test case unexpectedly valid TOML".format(name))
        try:
            actual = parse_config(text)
        except ValueError:
            continue
        except Exception as exc:  # noqa: BLE001
            raise AssertionError(
                "{}: raised non-ValueError {!r}".format(name, exc)) from exc
        raise AssertionError(
            "{}: invalid TOML accepted as {!r}".format(name, actual))


class TestFallbackDifferential(unittest.TestCase):
    def setUp(self):
        self.mod = _load_export_module()

    def test_valid_toml_matrix_matches_tomllib(self):
        for name, text in list(VALID_TOML_CASES.items()):
            expected = tomllib.loads(text).get("config", {})
            actual = self.mod.parse_config_fallback(text)
            self.assertTrue(_values_equal(actual, expected),
                            "{}: {!r} != {!r}".format(name, actual, expected))

    def test_date_time_values_match_tomllib(self):
        for name, text in DATE_TOML_CASES.items():
            expected = tomllib.loads(text)["config"]
            actual = self.mod.parse_config_fallback(text)
            self.assertEqual(actual, expected, name)
            self.assertIs(type(actual["a"]), type(expected["a"]), name)

    def test_invalid_toml_matrix_rejected_with_line_errors(self):
        for name, text in INVALID_TOML_CASES.items():
            with self.assertRaises(ValueError, msg=name) as ctx:
                self.mod.parse_config_fallback(text)
            message = str(ctx.exception)
            self.assertIn("line ", message, name)
            self.assertIn("invalid TOML", message, name)

    def test_review_probe_constructs_parsed_or_rejected_not_silently_lost(self):
        parse = self.mod.parse_config_fallback
        # Previously silently dropped on Python <3.11.
        self.assertEqual(
            parse('[[config.items]]\nname = "x"\n'),
            {"items": [{"name": "x"}]})
        self.assertEqual(parse('["config"]\na = 1\n'), {"a": 1})
        # Previously corrupted into {'"sub': {'key"': ...}}.
        self.assertEqual(
            parse('[config."sub.key"]\na = 1\n'),
            {"sub.key": {"a": 1}})
        # Previously silently overwritten / accepted.
        for text in ("[config]\na = 1\na = 2\n",
                     "[config]\na = 1__0\n",
                     "[config]\na = 1_.5\n"):
            with self.assertRaises(ValueError):
                parse(text)

    def test_shipped_workflow_exact_parity(self):
        text = (ROOT / "main.oxoflow").read_text()
        self.assertEqual(
            self.mod.parse_config_fallback(text),
            tomllib.loads(text)["config"])

    def test_differential_check_passes_current_parser(self):
        differential_check(self.mod.parse_config_fallback)


class TestFallbackMutations(unittest.TestCase):
    """Reintroduce the former fallback bugs and prove the differential
    matrix catches each regression."""

    def setUp(self):
        self.source = SCRIPT.read_text()
        self.original = _load_module_from_source(self.source, "orig")
        self.assertEqual(
            self.original["parse_config_fallback"](
                '[config]\na = 1\n'),
            {"a": 1})

    def _mutant(self, source):
        self.assertNotEqual(source, self.source)
        module = _load_module_from_source(source, "mutant")
        return module["parse_config_fallback"]

    def test_mutation_array_of_tables_dropped(self):
        old = ('def parse_config_fallback(text):\n'
               '    """Return the [config] table parsed by the embedded stdlib reader."""\n'
               '    return parse_toml_fallback(text).get("config", {})\n')
        self.assertEqual(self.source.count(old), 1)
        new = (
            "def parse_config_fallback(text):\n"
            "    # MUTANT: silently drop [[config...]] arrays of tables\n"
            "    lines = []\n"
            "    skipping = False\n"
            "    for line in text.splitlines():\n"
            "        if line.strip().startswith('[[config'):\n"
            "            skipping = True\n"
            "            continue\n"
            "        if skipping and line.lstrip().startswith('['):\n"
            "            skipping = False\n"
            "        if not skipping:\n"
            "            lines.append(line)\n"
            "    return parse_toml_fallback('\\n'.join(lines)).get('config', {})\n"
        )
        parse = self._mutant(self.source.replace(old, new, 1))
        with self.assertRaises(AssertionError):
            differential_check(parse)

    def test_mutation_quoted_header_dropped(self):
        old = ('def parse_config_fallback(text):\n'
               '    """Return the [config] table parsed by the embedded stdlib reader."""\n'
               '    return parse_toml_fallback(text).get("config", {})\n')
        new = (
            "def parse_config_fallback(text):\n"
            "    # MUTANT: silently drop quoted [\"config\"] headers\n"
            "    lines = [line for line in text.splitlines()\n"
            "             if not line.strip().startswith(('[\"config', \"['config\"))]\n"
            "    return parse_toml_fallback('\\n'.join(lines)).get('config', {})\n"
        )
        parse = self._mutant(self.source.replace(old, new, 1))
        with self.assertRaises(AssertionError):
            differential_check(parse)

    def test_mutation_quoted_dotted_key_corrupted(self):
        anchor = "def parse_toml_fallback(text):"
        self.assertEqual(self.source.count(anchor), 1)
        naive = (
            "def _parse_key(src, pos):\n"
            "    # MUTANT: quote-blind dotted split corrupts quoted keys\n"
            "    end = pos\n"
            "    while end < len(src) and src[end] not in '=]\\n':\n"
            "        end += 1\n"
            "    raw = src[pos:end].strip()\n"
            "    return end, tuple(part.strip() for part in raw.split('.'))\n\n\n"
        )
        parse = self._mutant(
            self.source.replace(anchor, naive + anchor, 1))
        self.assertEqual(
            parse('[config."sub.key"]\na = 1\n'),
            {'"sub': {'key"': {'a': 1}}})
        with self.assertRaises(AssertionError):
            differential_check(parse)

    def test_mutation_duplicate_key_overwritten(self):
        old = ('    if stem in nest:\n'
               '        raise _err(src, pos, "cannot overwrite a value")\n')
        self.assertEqual(self.source.count(old), 1)
        new = ('    if False:  # MUTANT: silently overwrite duplicate keys\n'
               '        raise _err(src, pos, "cannot overwrite a value")\n')
        parse = self._mutant(self.source.replace(old, new, 1))
        self.assertEqual(parse("[config]\na = 1\na = 2\n"), {"a": 2})
        with self.assertRaises(AssertionError):
            differential_check(parse)

    def test_mutation_numeric_underscores_lax(self):
        mutated = self.source
        replacements = [
            ("(?:_?[0-9])", "(?:_*[0-9])"),
            ("(?:_?[0-9A-Fa-f])", "(?:_*[0-9A-Fa-f])"),
            ("(?:_?[01])", "(?:_*[01])"),
            ("(?:_?[0-7])", "(?:_*[0-7])"),
        ]
        for old, new in replacements:
            self.assertIn(old, mutated)
            mutated = mutated.replace(old, new)
        old_line = "        text = match.group()\n"
        self.assertIn(old_line, mutated)
        mutated = mutated.replace(
            old_line,
            '        text = match.group().replace("_", "")  # MUTANT\n', 1)
        parse = self._mutant(mutated)
        self.assertEqual(parse("[config]\na = 1__0\n"), {"a": 10})
        with self.assertRaises(AssertionError):
            differential_check(parse)

    def test_mutation_rejecting_multiline_strings_detected(self):
        old = ('    if char == \'"\':\n'
               '        if src.startswith(\'"""\', pos):\n'
               '            return _parse_multiline_string(src, pos, False)\n')
        self.assertEqual(self.source.count(old), 1)
        new = ('    if char == \'"\':\n'
               '        if src.startswith(\'"""\', pos):\n'
               '            raise _err(src, pos, "MUTANT: multiline unsupported")\n')
        parse = self._mutant(self.source.replace(old, new, 1))
        with self.assertRaises(AssertionError):
            differential_check(parse)

    def test_mutation_load_config_universal_newlines_detected(self):
        old = ('    with open(path, "r", encoding="utf-8", newline="") as fh:\n'
               '        return parse_toml_fallback(fh.read())\n')
        self.assertEqual(self.source.count(old), 1)
        new = ('    with open(path, "r", encoding="utf-8") as fh:\n'
               '        return parse_toml_fallback(fh.read())\n')
        mutant = _load_module_from_source(
            self.source.replace(old, new, 1), "newline_mutant")
        original = _load_module_from_source(self.source, "newline_original")
        mutant["tomllib"] = None
        original["tomllib"] = None
        with tempfile.TemporaryDirectory(prefix="cr-mutant-") as tmp:
            wf = Path(tmp) / "cr.oxoflow"
            wf.write_bytes(b"[config]\na = 1\rb = 2\r")
            with self.assertRaises(ValueError):
                original["load_config"](str(wf))
            self.assertEqual(
                mutant["load_config"](str(wf)), {"a": 1, "b": 2})


class TestWorkflowBulkSamples(unittest.TestCase):
    def setUp(self):
        self.mod = _load_export_module()

    def _samples(self, text):
        return self.mod.workflow_bulk_samples(
            tomllib.loads(text))

    def test_explicit_bulk_samples_ignore_pairs(self):
        samples = self._samples(
            '[workflow]\nname = "w"\n'
            '[[sample_groups]]\nname = "cohort"\n'
            'samples = ["untreated", "treated"]\n'
            '[[sample_groups]]\nname = "batch"\n'
            'samples = ["b1", "b2"]\n'
            '[[pairs]]\npair_id = "Tmem26"\nexperiment = "Tmem26"\n'
            '[[pairs]]\npair_id = "chr1-1000-2000"\n'
            'experiment = "chr1-1000-2000"\n')
        self.assertEqual(samples, ["b1", "b2", "treated", "untreated"])
        shipped = (ROOT / "main.oxoflow").read_text()
        self.assertEqual(
            self.mod.workflow_bulk_samples(tomllib.loads(shipped)),
            ["treated", "untreated"])

    def test_pair_id_bulk_overlap_and_duplicates_fail_closed(self):
        base = (
            '[workflow]\nname = "w"\n'
            '[[sample_groups]]\nname = "cohort"\n'
            'samples = ["untreated", "treated"]\n')
        bad = [
            (base + '[[pairs]]\npair_id = "treated"\n'
             'experiment = "treated"\n',
             "pair_id 'treated' collides with a bulk sample name"),
            (base +
             '[[sample_groups]]\nname = "batch"\n'
             'samples = ["b1", "treated"]\n',
             "duplicate bulk sample id 'treated'"),
            (base + '[[sample_groups]]\nname = "cohort"\n'
             'samples = ["c1"]\n',
             "duplicate [[sample_groups]] name 'cohort'"),
            (base + '[[pairs]]\npair_id = "Tmem26"\nexperiment = "Tmem26"\n'
             '[[pairs]]\npair_id = "Tmem26"\nexperiment = "Tmem26"\n',
             "duplicate [[pairs]] pair_id 'Tmem26'"),
            ('[workflow]\nname = "w"\nsample_groups_file = "groups.tsv"\n'
             '[[sample_groups]]\nname = "cohort"\nsamples = ["s1"]\n',
             "cannot enumerate bulk samples/pairs from "
             "workflow.sample_groups_file"),
            ('[workflow]\nname = "w"\nsample_pattern = "bam/*.bam"\n'
             '[[sample_groups]]\nname = "cohort"\nsamples = ["s1"]\n',
             "cannot enumerate bulk samples/pairs from "
             "workflow.sample_pattern"),
            ('[config]\nsample_pattern = "bam/*.bam"\n'
             '[[sample_groups]]\nname = "cohort"\nsamples = ["s1"]\n',
             "cannot enumerate bulk samples/pairs from "
             "config.sample_pattern"),
            ('[workflow]\nname = "w"\n',
             "declares no [[sample_groups]] entries"),
            (base + '[[pairs]]\nexperiment = "x"\n',
             "needs a non-empty pair_id"),
        ]
        for text, needle in bad:
            with self.assertRaises(ValueError, msg=needle) as ctx:
                self._samples(text)
            self.assertIn(needle, str(ctx.exception))

    def test_bulk_samples_cli_parity_and_fail_closed(self):
        with tempfile.TemporaryDirectory(prefix="bulk-samples-") as tmp:
            tmp_path = Path(tmp)
            ok = tmp_path / "ok.oxoflow"
            ok.write_text(
                '[workflow]\nname = "w"\n'
                '[[sample_groups]]\nname = "cohort"\n'
                'samples = ["untreated", "treated"]\n'
                '[[sample_groups]]\nname = "batch"\n'
                'samples = ["b1"]\n'
                '[[pairs]]\npair_id = "Tmem26"\nexperiment = "Tmem26"\n')
            for py in (PY, "/usr/bin/python3"):
                if py != PY and not os.path.exists(py):
                    continue
                proc = subprocess.run(
                    [py, str(SCRIPT), "--bulk-samples", str(ok)],
                    capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stdout.strip(),
                                 "b1,treated,untreated")
                proc = subprocess.run(
                    [py, str(SCRIPT), "--runtime-bulk-samples", str(ok),
                     "untreated,treated,b1", "Tmem26"],
                    capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stdout.strip(),
                                 "b1,treated,untreated")
            overlap = tmp_path / "overlap.oxoflow"
            overlap.write_text(
                '[workflow]\nname = "w"\n'
                '[[sample_groups]]\nname = "cohort"\n'
                'samples = ["untreated", "treated"]\n'
                '[[pairs]]\npair_id = "treated"\nexperiment = "treated"\n')
            proc = subprocess.run(
                [PY, str(SCRIPT), "--bulk-samples", str(overlap)],
                capture_output=True, text=True)
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout, "")
            self.assertIn("pair_id 'treated' collides with a bulk sample name",
                          proc.stderr)

    def test_runtime_reconciliation_authoritative_or_fail_closed(self):
        text = (
            '[workflow]\nname = "w"\n'
            '[[sample_groups]]\nname = "cohort"\n'
            'samples = ["untreated", "treated"]\n'
            '[[pairs]]\npair_id = "chr1-1000-2000"\n'
            'experiment = "chr1-1000-2000"\n'
            '[[pairs]]\npair_id = "Tmem26"\nexperiment = "Tmem26"\n')
        document = tomllib.loads(text)
        resolve = self.mod.resolve_runtime_bulk_samples
        pairs = "Tmem26,chr1-1000-2000"
        # Baseline default and reordered --samples ready union.
        self.assertEqual(
            resolve(document, "Tmem26,chr1-1000-2000,treated,untreated",
                    pairs), ["treated", "untreated"])
        self.assertEqual(
            resolve(document, "untreated,treated,chr1-1000-2000,Tmem26",
                    pairs), ["treated", "untreated"])
        # Runtime --samples +@sheet / @sheet / filters are authoritative.
        self.assertEqual(
            resolve(document, "untreated,treated,g1", pairs),
            ["g1", "treated", "untreated"])
        self.assertEqual(
            resolve(document, "untreated,treated,x1", pairs),
            ["treated", "untreated", "x1"])
        self.assertEqual(
            resolve(document, "untreated,treated,g1", ""),
            ["g1", "treated", "untreated"])
        self.assertEqual(resolve(document, "treated", ""), ["treated"])
        # Runtime pair-name overlap / undeclared pairs / duplicates fail closed.
        # An all-pair sheet renders the same *set* as the baseline union; it
        # must fail closed instead of taking a set-equality baseline shortcut.
        for samples, runtime_pairs, needle in (
                ("untreated,treated,Tmem26", pairs, "overlap"),
                ("untreated,treated,Tmem26,chr1-1000-2000",
                 pairs, "overlap"),
                ("Tmem26", "", "overlap"),
                ("untreated,treated,g1", "Unknown", "undeclared pair_id"),
                ("untreated,untreated", pairs, "duplicate identifiers"),
                ("untreated,,treated", pairs, "malformed runtime")):
            with self.assertRaises(ValueError, msg=needle) as ctx:
                resolve(document, samples, runtime_pairs)
            self.assertIn(needle, str(ctx.exception))

    def test_sc_group_names_for_bulk_guards(self):
        text = (
            '[workflow]\nname = "w"\n'
            '[config]\nsc_groups = "g1,g2"\n'
            '[[sample_groups]]\nname = "cohort"\n'
            'samples = ["untreated", "treated"]\n'
            '[[pairs]]\npair_id = "Tmem26"\nexperiment = "Tmem26"\n'
            '[[values]]\nname = "sc_group"\nvalues = ["g1", "g2"]\n')
        self.assertEqual(
            self.mod.workflow_sc_group_names(tomllib.loads(text)),
            ["g1", "g2"])
        shipped = (ROOT / "main.oxoflow").read_text()
        self.assertEqual(
            self.mod.workflow_sc_group_names(tomllib.loads(shipped)),
            ["g1", "g2"])
        bad = [
            (text.replace('values = ["g1", "g2"]', 'values = ["g1", "g1"]'),
             "duplicate sc_group id 'g1'"),
            (text.replace('sc_groups = "g1,g2"', 'sc_groups = "g1,,g2"'),
             "malformed config.sc_groups"),
            (text.replace('values = ["g1", "g2"]', 'values = ["g1", 2]'),
             "empty/non-string id"),
            (text.replace('values = ["g1", "g2"]',
                          'values = ["Tmem26", "g2"]'),
             "collides with a [[pairs]] pair_id"),
        ]
        for bad_text, needle in bad:
            with self.assertRaises(ValueError, msg=needle) as ctx:
                self.mod.workflow_sc_group_names(tomllib.loads(bad_text))
            self.assertIn(needle, str(ctx.exception))
        for py in (PY, "/usr/bin/python3"):
            if py != PY and not os.path.exists(py):
                continue
            proc = subprocess.run(
                [py, str(SCRIPT), "--sc-group-names",
                 str(ROOT / "main.oxoflow")],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), "g1,g2")

    def test_mutation_runtime_reconciliation_ignored_detected(self):
        source = SCRIPT.read_text()
        old = ("    (bulk_static, pairs_static, bulk_declared,\n"
               "     pairs_declared) = "
               "_workflow_sample_sources_full(document)\n"
               "    samples = _split_runtime_list(runtime_samples_list, "
               "\"samples_list\")\n")
        self.assertEqual(source.count(old), 1)
        mutant_source = source.replace(
            old,
            "    return workflow_bulk_samples(document)  # MUTANT\n"
            "    samples = _split_runtime_list(runtime_samples_list, "
            "\"samples_list\")\n", 1)
        mutant = _load_module_from_source(mutant_source, "runtime_mutant")
        document = tomllib.loads(
            '[workflow]\nname = "w"\n'
            '[[sample_groups]]\nname = "cohort"\n'
            'samples = ["untreated", "treated"]\n'
            '[[pairs]]\npair_id = "Tmem26"\nexperiment = "Tmem26"\n')
        got = mutant["resolve_runtime_bulk_samples"](
            document, "untreated,treated,g1", "Tmem26")
        self.assertEqual(got, ["treated", "untreated"])
        self.assertNotEqual(
            got,
            self.mod.resolve_runtime_bulk_samples(
                document, "untreated,treated,g1", "Tmem26"))


    def test_mutation_restored_baseline_shortcut_detected(self):
        source = SCRIPT.read_text()
        old = '''    canonical_baselines = {
        tuple(sorted(static_union)),
        tuple(list(bulk_declared) + list(pairs_declared)),
    }
    # Check overlap against both declared and rendered pair IDs: a runtime
    # @sheet replacement can drop pairs_list from the rendered config while
    # still selecting a declared pair ID as a bulk sample.
    overlap = sorted(set(samples) & (set(pairs) | set(pairs_static)))
    if overlap:
        baseline = (
            set(samples) == static_union
            and set(pairs) == set(pairs_static)
            and tuple(samples) in canonical_baselines
        )
        if baseline:
            return bulk_static
        raise ValueError('''
        mutant_old = '''    if set(samples) == static_union and set(pairs) == set(pairs_static):
        return bulk_static  # MUTANT: restored baseline shortcut
    overlap = sorted(set(samples) & (set(pairs) | set(pairs_static)))
    if overlap:
        raise ValueError('''
        self.assertEqual(source.count(old), 1)
        mutant_source = source.replace(old, mutant_old, 1)
        mutant = _load_module_from_source(mutant_source,
                                          "baseline_shortcut_mutant")
        document = tomllib.loads(
            '[workflow]\nname = "w"\n'
            '[[sample_groups]]\nname = "cohort"\n'
            'samples = ["untreated", "treated"]\n'
            '[[pairs]]\npair_id = "chr1-1000-2000"\n'
            'experiment = "chr1-1000-2000"\n'
            '[[pairs]]\npair_id = "Tmem26"\nexperiment = "Tmem26"\n')
        all_pair = "untreated,treated,Tmem26,chr1-1000-2000"
        pairs = "Tmem26,chr1-1000-2000"
        self.assertEqual(
            mutant["resolve_runtime_bulk_samples"](document, all_pair, pairs),
            ["treated", "untreated"])
        with self.assertRaises(ValueError) as ctx:
            self.mod.resolve_runtime_bulk_samples(document, all_pair, pairs)
        self.assertIn("overlap", str(ctx.exception))


class TestRealPre311Interpreter(unittest.TestCase):
    @staticmethod
    def _normalize(value):
        if isinstance(value, dict):
            return {key: TestRealPre311Interpreter._normalize(item)
                    for key, item in value.items()}
        if isinstance(value, list):
            return [TestRealPre311Interpreter._normalize(item)
                    for item in value]
        if isinstance(value, float):
            if math.isnan(value):
                return {"__float__": "nan"}
            if math.isinf(value):
                return {"__float__": "inf" if value > 0 else "-inf"}
        if hasattr(value, "isoformat"):
            return {"__type__": type(value).__name__,
                    "value": value.isoformat()}
        return value

    def test_real_pre311_python_parity_and_fail_closed(self):
        py = _find_pre311_python()
        if py is None:
            self.skipTest(
                "no Python 3.8-3.10 interpreter without tomllib available")
        with tempfile.TemporaryDirectory(prefix="export-pre311-") as tmp:
            tmp_path = Path(tmp)
            # Full valid/invalid matrix through one real pre-3.11 process.
            cases_path = tmp_path / "cases.json"
            cases_path.write_text(json.dumps({
                "valid": VALID_TOML_CASES,
                "dates": DATE_TOML_CASES,
                "invalid": INVALID_TOML_CASES,
            }))
            driver = tmp_path / "driver.py"
            driver.write_text(
                "import importlib.util, json, math, sys\n"
                "spec = importlib.util.spec_from_file_location('ec', sys.argv[1])\n"
                "mod = importlib.util.module_from_spec(spec)\n"
                "spec.loader.exec_module(mod)\n"
                "with open(sys.argv[2]) as fh:\n"
                "    cases = json.load(fh)\n"
                "def norm(v):\n"
                "    if isinstance(v, dict):\n"
                "        return {k: norm(x) for k, x in v.items()}\n"
                "    if isinstance(v, list):\n"
                "        return [norm(x) for x in v]\n"
                "    if isinstance(v, float):\n"
                "        if math.isnan(v): return {'__float__': 'nan'}\n"
                "        if math.isinf(v): return {'__float__': 'inf' if v > 0 else '-inf'}\n"
                "    if hasattr(v, 'isoformat'):\n"
                "        return {'__type__': type(v).__name__, 'value': v.isoformat()}\n"
                "    return v\n"
                "out = {}\n"
                "for group in ('valid', 'dates'):\n"
                "    res = {}\n"
                "    for name, text in cases[group].items():\n"
                "        try:\n"
                "            res[name] = {'ok': norm(mod.parse_config_fallback(text))}\n"
                "        except Exception as exc:\n"
                "            res[name] = {'error': type(exc).__name__, 'message': str(exc)}\n"
                "    out[group] = res\n"
                "res = {}\n"
                "for name, text in cases['invalid'].items():\n"
                "    try:\n"
                "        value = mod.parse_config_fallback(text)\n"
                "        res[name] = {'ok': norm(value)}\n"
                "    except Exception as exc:\n"
                "        res[name] = {'error': type(exc).__name__, 'message': str(exc)}\n"
                "out['invalid'] = res\n"
                "print(json.dumps(out))\n"
            )
            proc = subprocess.run(
                [py, str(driver), str(SCRIPT), str(cases_path)],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            results = json.loads(proc.stdout)
            for group, cases in (("valid", VALID_TOML_CASES),
                                 ("dates", DATE_TOML_CASES)):
                for name, text in cases.items():
                    self.assertIn("ok", results[group][name],
                                  "{}: {}".format(
                                      name, results[group][name].get("error")))
                    expected = self._normalize(
                        tomllib.loads(text).get("config", {}))
                    self.assertEqual(results[group][name]["ok"], expected,
                                     "{} under {}".format(name, py))
            for name in INVALID_TOML_CASES:
                entry = results["invalid"][name]
                self.assertIn("error", entry, name)
                self.assertEqual(entry["error"], "TomlDecodeError", name)
                self.assertIn("invalid TOML", entry["message"], name)
                self.assertIn("line ", entry["message"], name)
            # Shipped workflow CLI: fallback output must equal tomllib JSON.
            out_fb = tmp_path / "main-fallback.json"
            proc = subprocess.run(
                [py, str(SCRIPT), str(ROOT / "main.oxoflow"), str(out_fb)],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out_ref = tmp_path / "main-tomllib.json"
            proc_ref = subprocess.run(
                [PY, str(SCRIPT), str(ROOT / "main.oxoflow"), str(out_ref)],
                capture_output=True, text=True)
            self.assertEqual(proc_ref.returncode, 0, proc_ref.stderr)
            self.assertEqual(out_fb.read_bytes(), out_ref.read_bytes())
            expected_main = tomllib.loads(
                (ROOT / "main.oxoflow").read_text())["config"]
            self.assertTrue(_values_equal(
                json.loads(out_fb.read_text()), expected_main))
            self.assertEqual(json.loads(out_fb.read_text())["project_name"],
                             "myData")
            # Representative reviewer probe cases through the real CLI.
            probe_cases = {
                "aot": ('[[config.items]]\nname = "x"\n',
                        {"items": [{"name": "x"}]}),
                "quoted-header": ('["config"]\na = 1\n', {"a": 1}),
                "quoted-dotted": (
                    '[config."sub.key"]\na = 1\n',
                    {"sub.key": {"a": 1}}),
                "multiline": (
                    '[config]\na = """\nhello\nworld"""\n',
                    {"a": "hello\nworld"}),
            }
            for name, (text, expected) in probe_cases.items():
                wf = tmp_path / ("probe-" + name + ".oxoflow")
                wf.write_text(text)
                out = tmp_path / ("probe-" + name + ".json")
                proc = subprocess.run(
                    [py, str(SCRIPT), str(wf), str(out)],
                    capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0,
                                 "{}: {}".format(name, proc.stderr))
                self.assertEqual(json.loads(out.read_text()), expected, name)
            # Valid CRLF CLI parity between the real pre-3.11 fallback and
            # the tomllib interpreter.
            crlf_wf = tmp_path / "crlf.oxoflow"
            crlf_wf.write_bytes(b"[config]\r\na = 1\r\nb = [2,\r\n3]\r\n")
            crlf_outputs = []
            for py_exec in (py, PY):
                crlf_out = tmp_path / (
                    "crlf-" + ("pre311" if py_exec == py else "tomllib") + ".json")
                proc = subprocess.run(
                    [py_exec, str(SCRIPT), str(crlf_wf), str(crlf_out)],
                    capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                crlf_outputs.append(crlf_out.read_bytes())
            self.assertEqual(crlf_outputs[0], crlf_outputs[1])
            self.assertEqual(json.loads(crlf_outputs[0]), {"a": 1, "b": [2, 3]})
            # Representative invalid TOML through the real CLI, including lone
            # CR files (universal-newline translation would have accepted
            # them on Python <3.11).
            for name in ("duplicate_key", "bad_underscore_double",
                         "lone_cr_line_endings", "lone_cr_in_comment",
                         "bare_cr_multiline_literal"):
                wf = tmp_path / ("invalid-" + name + ".oxoflow")
                wf.write_bytes(INVALID_TOML_CASES[name].encode("utf-8"))
                out = tmp_path / ("invalid-" + name + ".json")
                proc = subprocess.run(
                    [py, str(SCRIPT), str(wf), str(out)],
                    capture_output=True, text=True)
                self.assertNotEqual(proc.returncode, 0, name)
                self.assertIn("invalid TOML", proc.stderr, name)
                self.assertIn("line ", proc.stderr, name)
                self.assertFalse(out.exists(), name)
            # Guard helper under the real pre-3.11 interpreter: explicit bulk
            # samples parse and pair/bulk overlap fails closed.
            proc = subprocess.run(
                [py, str(SCRIPT), "--bulk-samples", str(ROOT / "main.oxoflow")],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), "treated,untreated")
            overlap = tmp_path / "overlap.oxoflow"
            overlap.write_text(
                '[workflow]\nname = "w"\n'
                '[[sample_groups]]\nname = "cohort"\n'
                'samples = ["untreated", "treated"]\n'
                '[[pairs]]\npair_id = "treated"\nexperiment = "treated"\n')
            proc = subprocess.run(
                [py, str(SCRIPT), "--bulk-samples", str(overlap)],
                capture_output=True, text=True)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("pair_id 'treated' collides with a bulk sample name",
                          proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
