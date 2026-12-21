#!/usr/bin/env python3
"""Static guard: every script referenced by a rule shell (including dynamic
invocations inside $(), via shell variables, and transitive script chains)
must be declared as a rule input so the engine source-links it into external
--workdir runs. Also covers shell comments/quoting and mutation sensitivity.
"""
import re
import tempfile
import unittest
from pathlib import Path

import tomllib

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
_SCRIPT_REF_RE = re.compile(
    r"scripts/[A-Za-z0-9_./-]+\.(?:py|sh|R|r|pl|rb|awk)")
_DYNAMIC_SCRIPT_REF_RE = re.compile(
    r"scripts/[A-Za-z0-9_./${}*?\[\]-]*[\$*\[?]"
    r"[A-Za-z0-9_./${}*?\[\]-]*\.(?:py|sh|R|r|pl|rb|awk)")


def strip_shell_comments(shell):
    """Remove `#` comments outside single/double quotes."""
    out = []
    i = 0
    quote = None
    escape = False
    while i < len(shell):
        ch = shell[i]
        if escape:
            out.append(ch)
            escape = False
            i += 1
            continue
        if quote == '"' and ch == "\\":
            out.append(ch)
            escape = True
            i += 1
            continue
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "#" and (i == 0 or shell[i - 1] in " \t\n;&|("):
            while i < len(shell) and shell[i] != "\n":
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _script_files(scripts_root):
    scripts_root = Path(scripts_root)
    files = {}
    if scripts_root.is_dir():
        for path in sorted(scripts_root.rglob("*")):
            if path.is_file():
                rel = path.relative_to(scripts_root).as_posix()
                files["scripts/" + rel] = rel
    return files


def _closure(refs, unresolved, scripts_root, known):
    """Resolve each script reference and its transitive script dependencies."""
    seen = set()
    stack = list(refs)
    root_files = list(known.values())
    while stack:
        ref = stack.pop()
        if ref in seen:
            continue
        if not ref.startswith("scripts/"):
            unresolved.add(ref)
            continue
        rel = ref[len("scripts/"):]
        path = Path(scripts_root) / rel
        if not path.is_file():
            unresolved.add(ref)
            continue
        seen.add(ref)
        text = path.read_text(errors="replace")
        for match in _SCRIPT_REF_RE.finditer(text):
            dep = match.group(0)
            if dep not in seen:
                stack.append(dep)
        for match in re.finditer(
                r"(?m)^\s*(?:from|import)\s+([A-Za-z_][A-Za-z0-9_]*)", text):
            module = match.group(1)
            if (Path(scripts_root) / (module + ".py")).is_file():
                dep = "scripts/" + module + ".py"
                if dep not in seen:
                    stack.append(dep)
        for other_rel in root_files:
            base = Path(other_rel).name
            if other_rel == rel:
                continue
            sibling = (re.search(
                r"(?<![A-Za-z0-9_.-])" + re.escape(other_rel)
                + r"(?![A-Za-z0-9_.-])", text)
                or re.search(
                    r"['\"]" + re.escape(base) + r"['\"]", text))
            if sibling:
                dep = "scripts/" + other_rel
                if dep not in seen:
                    stack.append(dep)
    return seen


def shell_script_refs(shell, scripts_root=SCRIPTS):
    """Return (resolved_refs, unresolved_dynamic_refs) for one shell."""
    clean = strip_shell_comments(shell)
    known = _script_files(scripts_root)
    refs = set()
    dynamic = set()
    var_dirs = {}
    for match in re.finditer(
            r"(?:^|[;&\s])([A-Za-z_][A-Za-z0-9_]*)=([^\s;&|]+)", clean):
        name = match.group(1)
        value = match.group(2).strip("'\"")
        if value in ("scripts", "./scripts"):
            var_dirs[name] = "scripts"
        elif value.startswith("scripts/"):
            refs.add(value)
        else:
            assigned_refs = _SCRIPT_REF_RE.findall(value)
            if assigned_refs:
                refs.update(assigned_refs)
            elif "scripts" in value:
                dynamic.add(value)
    for match in _SCRIPT_REF_RE.finditer(clean):
        refs.add(match.group(0))
    for match in _DYNAMIC_SCRIPT_REF_RE.finditer(clean):
        dynamic.add(match.group(0))
    for match in re.finditer(
            r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?/"
            r"([A-Za-z0-9_./-]+\.(?:py|sh|R|r|pl|rb|awk))", clean):
        name, rest = match.group(1), match.group(2)
        if name in var_dirs:
            refs.add(var_dirs[name] + "/" + rest)
        else:
            dynamic.add("${}/{}".format(name, rest))
    for match in re.finditer(
            r"\$\([^)]*\)/[A-Za-z0-9_./-]+\.(?:py|sh|R|r|pl|rb|awk)", clean):
        dynamic.add(match.group(0))
    for ref, rel in known.items():
        base = Path(rel).name
        if re.search(
                r"(?:^|[\s'\"$/])" + re.escape(base) + r"(?:[\s'\"]|$)",
                clean):
            refs.add(ref)
    resolved = _closure(refs, dynamic, scripts_root, known)
    return resolved, dynamic


def rule_declared_scripts(rule):
    declared = set()

    def walk(value):
        if isinstance(value, str):
            value = value.strip()
            if value.startswith("./"):
                value = value[2:]
            if value.startswith("scripts/") and not any(
                    ch in value for ch in "*?[]{}"):
                declared.add(value)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)

    walk(rule.get("input", []))
    return declared


def script_linking_errors(rules, scripts_root=SCRIPTS):
    errors = []
    for rule in rules:
        name = rule.get("name", "<unnamed>")
        shell = rule.get("shell", "")
        if not shell:
            continue
        resolved, dynamic = shell_script_refs(shell, scripts_root)
        declared = rule_declared_scripts(rule)
        missing = sorted(resolved - declared)
        if missing:
            errors.append(
                "rule {} shell references undeclared script(s): {}".format(
                    name, ", ".join(missing)))
        if dynamic:
            errors.append(
                "rule {} has unresolved dynamic script reference(s): {}".format(
                    name, ", ".join(sorted(dynamic))))
    return errors


class TestRuleScriptSourceLinking(unittest.TestCase):
    def setUp(self):
        self.wf_text = (ROOT / "main.oxoflow").read_text()
        self.wf = tomllib.loads(self.wf_text)
        self.rules = self.wf["rules"]

    def _errors(self, rules=None, scripts_root=SCRIPTS):
        return script_linking_errors(
            self.rules if rules is None else rules, scripts_root)

    def test_every_shell_script_and_transitive_closure_is_declared(self):
        self.assertEqual(self._errors(), [])
        rules = {r["name"]: r for r in self.rules}
        for name, expected in {
                "validate_bulk_samples": "scripts/export_config.py",
                "annotate_genes": "scripts/annotate_genes.py",
                "ucsc_hub": "scripts/ucsc_hub.py",
                "config_export": "scripts/export_config.py",
                "merge_bams": "scripts/export_config.py",
                "coverage": "scripts/export_config.py",
                "merge_sc_bams": "scripts/export_config.py",
                "coverage_sc": "scripts/export_config.py"}.items():
            self.assertIn(expected, rules[name].get("input", []), name)

    def test_mutation_undeclared_dynamic_substitution_detected(self):
        rules = [dict(r) for r in self.rules]
        for rule in rules:
            if rule["name"] == "annotate_genes":
                rule["shell"] = (
                    rule["shell"].rstrip() +
                    "\nhelper=$(python3 scripts/export_config.py --x)\n")
        errors = self._errors(rules)
        self.assertTrue(any("scripts/export_config.py" in e for e in errors),
                        errors)

    def test_mutation_undeclared_variable_and_directory_refs_detected(self):
        rules = [dict(r) for r in self.rules]
        for rule in rules:
            if rule["name"] == "annotate_genes":
                rule["shell"] = (
                    rule["shell"].rstrip() +
                    '\nHELPER=scripts/export_config.py\n'
                    'python3 "$HELPER"\n'
                    'SDIR=scripts\n'
                    'python3 "$SDIR/export_config.py"\n')
        errors = self._errors(rules)
        self.assertTrue(any("scripts/export_config.py" in e for e in errors),
                        errors)

    def test_mutation_dynamic_path_tail_and_globs_detected(self):
        for snippet in (
                "python3 scripts/${HELPER_NAME}.py\n",
                "python3 scripts/$HELPER.py\n",
                "python3 scripts/*.py\n",
                "python3 scripts/helpers/$NAME.py\n"):
            rules = [dict(r) for r in self.rules]
            for rule in rules:
                if rule["name"] == "annotate_genes":
                    rule["shell"] = rule["shell"].rstrip() + "\n" + snippet
            errors = self._errors(rules)
            self.assertTrue(any("unresolved dynamic script" in e for e in errors),
                            (snippet, errors))

    def test_mutation_unresolved_dynamic_script_ref_detected(self):
        rules = [dict(r) for r in self.rules]
        for rule in rules:
            if rule["name"] == "annotate_genes":
                rule["shell"] = (
                    rule["shell"].rstrip() +
                    '\npython3 "$(pwd)/helper.py"\n')
        errors = self._errors(rules)
        self.assertTrue(any("unresolved dynamic script" in e for e in errors),
                        errors)

    def test_mutation_removed_script_input_detected(self):
        rules = [dict(r) for r in self.rules]
        for rule in rules:
            if rule["name"] == "merge_sc_bams":
                rule["input"] = [p for p in rule["input"]
                                 if p != "scripts/export_config.py"]
        errors = self._errors(rules)
        self.assertTrue(any("scripts/export_config.py" in e for e in errors),
                        errors)

    def test_mutation_transitive_script_chain_detected(self):
        with tempfile.TemporaryDirectory(prefix="script-chain-") as tmp:
            scripts = Path(tmp) / "scripts"
            scripts.mkdir()
            (scripts / "a.py").write_text(
                'import subprocess\n'
                'subprocess.run(["python3", "scripts/b.py"])\n')
            (scripts / "b.py").write_text("print('b')\n")
            rule = {
                "name": "chain",
                "input": ["scripts/a.py"],
                "shell": "python3 scripts/a.py\n",
            }
            errors = script_linking_errors([rule], scripts)
            self.assertTrue(any("scripts/b.py" in e for e in errors), errors)
            rule["input"].append("scripts/b.py")
            self.assertEqual(script_linking_errors([rule], scripts), [])
            # Python-import transitive dependency is also caught.
            (scripts / "c.py").write_text("import d\n")
            (scripts / "d.py").write_text("value = 1\n")
            rule2 = {
                "name": "import-chain",
                "input": ["scripts/c.py"],
                "shell": "python3 scripts/c.py\n",
            }
            errors = script_linking_errors([rule2], scripts)
            self.assertTrue(any("scripts/d.py" in e for e in errors), errors)
            rule2["input"].append("scripts/d.py")
            self.assertEqual(script_linking_errors([rule2], scripts), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
