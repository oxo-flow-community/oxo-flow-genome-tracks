#!/usr/bin/env python3
"""Static guard: every script referenced by a rule shell must be declared as
a rule input so the engine source-links it into external --workdir runs.
Fail-closed for any dynamic/glob/interpolation/quote-concatenated or
variable-carried path rooted at scripts/ (or a tracked VAR=scripts dir), and
covers shell comments/quoting, transitive script chains, and mutation
sensitivity.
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
_SCRIPT_EXT_RE = re.compile(r"\.(?:py|sh|R|r|pl|rb|awk)(?![A-Za-z0-9_])")
_SCRIPT_EXT_END_RE = re.compile(r"\.(?:py|sh|R|r|pl|rb|awk)$")


def _consume_backtick(text, start):
    """Return index after a backtick command substitution (or len)."""
    i = start + 1
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == "`":
            return i + 1
        i += 1
    return len(text)


def _consume_quoted(text, start, quote):
    i = start + 1
    while i < len(text):
        ch = text[i]
        if quote == "'":
            if ch == "'":
                return i + 1
            i += 1
            continue
        if ch == "\\":
            i += 2
            continue
        if ch == '"':
            return i + 1
        if ch == "$" and i + 1 < len(text):
            if text[i + 1] == "(":
                i = _consume_command_sub(text, i)
                continue
            if text[i + 1] == "{":
                i = _consume_brace(text, i)
                continue
        if ch == "`":
            i = _consume_backtick(text, i)
            continue
        i += 1
    return len(text)


def _consume_command_sub(text, start):
    """Consume a balanced $( ... ) starting at '$'; nested constructs allowed."""
    i = start + 2
    depth = 1
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "'":
            i = _consume_quoted(text, i, "'")
            continue
        if ch == '"':
            i = _consume_quoted(text, i, '"')
            continue
        if ch == "`":
            i = _consume_backtick(text, i)
            continue
        if ch == "$" and i + 1 < len(text):
            if text[i + 1] == "(":
                i = _consume_command_sub(text, i)
                continue
            if text[i + 1] == "{":
                i = _consume_brace(text, i)
                continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(text)


def _consume_brace(text, start):
    """Consume a balanced ${ ... } starting at '$'; nested constructs allowed."""
    i = start + 2
    depth = 1
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "'":
            i = _consume_quoted(text, i, "'")
            continue
        if ch == '"':
            i = _consume_quoted(text, i, '"')
            continue
        if ch == "`":
            i = _consume_backtick(text, i)
            continue
        if ch == "$" and i + 1 < len(text):
            if text[i + 1] == "(":
                i = _consume_command_sub(text, i)
                continue
            if text[i + 1] == "{":
                i = _consume_brace(text, i)
                continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(text)


_NON_SCRIPT_EXT_RE = re.compile(
    r"\.(?:log|txt|md|tsv|csv|json|ya?ml|bed|bam|bai|bw|pdf|html|xml|"
    r"dat|out|tmp)$")
_ASSIGN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.S)
_VAR_PATH_RE = re.compile(
    r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))/")
_SCRIPT_IN_WORD_RE = re.compile(r"(?:^|[^A-Za-z0-9_.-])(scripts/)")


def _shell_words(clean):
    """Split a shell string into words, keeping quotes/expansions intact."""
    words = []
    buf = []
    i = 0
    n = len(clean)
    while i < n:
        ch = clean[i]
        if ch.isspace() or ch in ";&|<>()":
            if buf:
                words.append("".join(buf))
                buf = []
            i += 1
            continue
        if ch in ("'", '"'):
            end = _consume_quoted(clean, i, ch)
            buf.append(clean[i:end])
            i = end
            continue
        if ch == "`":
            end = _consume_backtick(clean, i)
            buf.append(clean[i:end])
            i = end
            continue
        if ch == "$" and i + 1 < n and clean[i + 1] == "(":
            end = _consume_command_sub(clean, i)
            buf.append(clean[i:end])
            i = end
            continue
        if ch == "$" and i + 1 < n and clean[i + 1] == "{":
            end = _consume_brace(clean, i)
            buf.append(clean[i:end])
            i = end
            continue
        if ch == "\\":
            step = min(n, i + 2)
            buf.append(clean[i:step])
            i = step
            continue
        buf.append(ch)
        i += 1
    if buf:
        words.append("".join(buf))
    return words


def _mask_substitutions(text, substitutions):
    """Replace command substitutions/backticks with numbered placeholders,
    collecting inner command text for recursive scanning and a placeholder ->
    original-text map for error messages. Single-quoted text is unchanged."""
    out = []
    i = 0
    n = len(text)
    quote = None
    placeholders = {}

    def mask(raw, end):
        ph = "$__DYN{}__".format(len(substitutions))
        if raw.startswith("$("):
            inner = text[i + 2:max(i + 2, end - 1)]
        else:
            inner = text[i + 1:max(i + 1, end - 1)]
        substitutions.append(inner)
        placeholders[ph] = text[i:end]
        out.append(ph)

    while i < n:
        ch = text[i]
        if quote == "'":
            out.append(ch)
            if ch == "'":
                quote = None
            i += 1
            continue
        if quote == '"':
            if ch == "\\":
                step = min(n, i + 2)
                out.append(text[i:step])
                i = step
                continue
            if ch == '"':
                quote = None
                out.append(ch)
                i += 1
                continue
            if ch == "`":
                end = _consume_backtick(text, i)
                mask(text[i:end], end)
                i = end
                continue
            if ch == "$" and i + 1 < n and text[i + 1] == "(":
                end = _consume_command_sub(text, i)
                mask(text[i:end], end)
                i = end
                continue
            out.append(ch)
            i += 1
            continue
        if ch == "\\":
            step = min(n, i + 2)
            out.append(text[i:step])
            i = step
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "`":
            end = _consume_backtick(text, i)
            mask(text[i:end], end)
            i = end
            continue
        if ch == "$" and i + 1 < n and text[i + 1] == "(":
            end = _consume_command_sub(text, i)
            mask(text[i:end], end)
            i = end
            continue
        out.append(ch)
        i += 1
    return "".join(out), placeholders

def _normalize_word(word):
    """Remove shell quote characters to expose adjacent literal fragments."""
    return re.sub(r"[\"']", "", word)


def _has_dynamic_marker(text):
    return bool(re.search(r"[\\$`*?\[\]{}]", text))


def _is_dynamic_extension(expr):
    """True when the final extension itself is a shell expansion."""
    dot = expr.rfind(".")
    if dot < 0 or dot + 1 >= len(expr):
        return False
    start = dot + 1
    if expr.startswith("$(", start):
        end = _consume_command_sub(expr, start)
    elif expr.startswith("${", start):
        end = _consume_brace(expr, start)
    elif expr[start] == "$":
        end = start + 1
        while end < len(expr) and (expr[end].isalnum() or expr[end] == "_"):
            end += 1
    elif expr[start] == "`":
        end = _consume_backtick(expr, start)
    else:
        return False
    return end == len(expr)


def _unknown_var_is_script_like(tail):
    """Conservative script reference check for an untracked $VAR/ path."""
    if not tail:
        return False
    if _SCRIPT_EXT_END_RE.search(tail) or _is_dynamic_extension(tail):
        return True
    if _has_dynamic_marker(tail):
        if _SCRIPT_EXT_RE.search(tail):
            return True
        if _NON_SCRIPT_EXT_RE.search(tail):
            return False
        return True
    return False


def _analyze_word(target, var_dirs, literal, dynamic, placeholders=None):
    def restore(value):
        if placeholders:
            for ph, raw in placeholders.items():
                value = value.replace(ph, raw)
        return value

    norm = _normalize_word(target)
    matched_scripts = False
    for match in _SCRIPT_IN_WORD_RE.finditer(norm):
        matched_scripts = True
        start = match.start(1)
        expr = norm[start:].split(None, 1)[0]
        prefix = norm[:start]
        # Only an adjacent (space-free) dynamic word prefix means the path
        # itself is dynamically rooted (quoted prose before the path is not).
        if not any(ch.isspace() for ch in prefix) and _has_dynamic_marker(prefix):
            dynamic.add(restore(norm))
            continue
        if re.fullmatch(r"scripts/[A-Za-z0-9_./-]*", expr):
            if _SCRIPT_REF_RE.fullmatch(expr):
                literal.add(expr)
        else:
            dynamic.add(restore(expr))
    if matched_scripts:
        return
    var_matched = False
    for match in _VAR_PATH_RE.finditer(norm):
        var_matched = True
        var = match.group(1) or match.group(2)
        tail = norm[match.end():].split(None, 1)[0]
        expr = match.group(0) + tail
        if var in var_dirs:
            if re.fullmatch(r"[A-Za-z0-9_./-]*", tail):
                if tail:
                    normalized = var_dirs[var] + "/" + tail
                    if _SCRIPT_REF_RE.fullmatch(normalized):
                        literal.add(normalized)
            else:
                dynamic.add(restore(expr))
        elif _unknown_var_is_script_like(tail):
            dynamic.add(restore(expr))
    if var_matched:
        return
    # Dynamic script-looking path outside scripts/ (e.g. nested $()/backtick
    # prefixes with a slash); preserve safe cases without a path slash.
    if ("/" in norm and _SCRIPT_EXT_END_RE.search(norm)
            and _has_dynamic_marker(norm)):
        dynamic.add(restore(norm))


def _scan_script_paths(clean, var_dirs):
    """Return (literal_refs, dynamic_refs), fail-closed for scripts/ paths.

    Every shell word is analyzed after quote-concatenation normalization;
    command substitutions and backticks are masked to a dynamic placeholder
    and their inner commands scanned recursively. Any path rooted at scripts/
    (or a tracked scripts directory variable) with expansions, globs,
    interpolation, quote-adjacent fragments, or a variable-carried filename is
    unresolved dynamic, regardless of extension. Fully literal script paths
    become refs; fully literal non-script files under scripts/ (e.g.
    README.md) are ignored. Untracked $VAR/ tails are reported when
    script-like; non-script paths outside scripts/ stay ignored.
    """
    literal = set()
    dynamic = set()

    def scan(text):
        substitutions = []
        masked, placeholders = _mask_substitutions(text, substitutions)
        words = _shell_words(masked)
        for word in words:
            match = _ASSIGN_RE.match(word)
            if not match:
                continue
            value = _normalize_word(match.group(2)).rstrip("/")
            if value in ("scripts", "./scripts"):
                var_dirs[match.group(1)] = "scripts"
        for word in words:
            match = _ASSIGN_RE.match(word)
            target = match.group(2) if match else word
            _analyze_word(target, var_dirs, literal, dynamic, placeholders)
        for inner in substitutions:
            scan(inner)

    scan(clean)
    return literal, dynamic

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
        if value.rstrip("/") in ("scripts", "./scripts"):
            var_dirs[name] = "scripts"
    for match in _SCRIPT_REF_RE.finditer(clean):
        refs.add(match.group(0))
    literal_paths, dynamic_paths = _scan_script_paths(clean, var_dirs)
    refs.update(literal_paths)
    dynamic.update(dynamic_paths)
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


def _load_module_from_source(source, name):
    """Load a mutated copy of this module for mutation self-tests."""
    import types
    module = types.ModuleType(name)
    module.__file__ = __file__
    exec(compile(source, __file__, "exec"), module.__dict__)
    return module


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

    def test_dynamic_path_tails_substitutions_backticks_and_globs(self):
        snippets = (
            "python3 scripts/${HELPER_NAME}.py\n",
            "python3 scripts/$HELPER.py\n",
            "python3 scripts/*.py\n",
            "python3 scripts/?.py\n",
            "python3 scripts/[ab].py\n",
            "python3 scripts/[0-9].py\n",
            "python3 scripts/[[:alpha:]].py\n",
            "python3 scripts/[!a].py\n",
            "python3 scripts/helpers/$NAME.py\n",
            "python3 scripts/$(basename helper).py\n",
            "python3 scripts/`echo helper`.py\n",
            "python3 \"scripts/$(basename helper).py\"\n",
            "python3 \"scripts/$(basename ucsc_hub)\".py\n",
            "python3 \"scripts/`echo ucsc_hub`\".py\n",
            "python3 \"scripts/${NAME}\".py\n",
            "python3 \"scripts/$(basename helper)\"`${EXT}`\n",
            "python3 scripts/helper.p?\n",
            "python3 scripts/helper.[p]y\n",
            "python3 scripts/helper.p[y]\n",
            "python3 scripts/helper.*\n",
            "python3 scripts/*\n",
            "H=helper.py\npython3 scripts/$H\n",
            "H=helper.py\npython3 \"scripts/$H\"\n",
            "H=helper.py\npython3 \"scripts/$H\".py\n",
            "python3 scripts/$(date).log\n",
            "python3 scripts/*.log\n",
            "python3 scripts/[ab].txt\n",
            "python3 scripts/${YEAR}/data.txt\n",
            "python3 \"$OTHER/helper.p?\"\n",
            "python3 \"$OTHER/$(basename helper)\"\n",
            "python3 scripts/$(dirname \"$(pwd)\")/helper.py\n",
            "python3 scripts/$(echo $(basename helper)).py\n",
            "python3 scripts/$(echo `basename helper`).py\n",
            "python3 scripts/`echo $(basename helper)`.py\n",
            "python3 scripts/${DIR:-$(basename helper)}/run.py\n",
            "python3 scripts/$(echo helper.py)\n",
            "python3 scripts/$(echo \")\").py\n",
            "python3 scripts/$( (basename helper) ).py\n",
            "python3 scripts/$(basename helper).${EXT}\n",
            "python3 \"$OTHER/$(basename helper).py\"\n",
            "python3 \"${OTHER}/`echo helper`.py\"\n",
            "SDIR=scripts\npython3 \"$SDIR/$(basename helper).py\"\n",
            "SDIR=scripts\npython3 \"$SDIR/`echo helper`.py\"\n",
            "SDIR=scripts\npython3 \"$SDIR/ucsc_hub\".py\n",
            "SDIR=scripts\npython3 \"$SDIR/helper.p?\"\n",
            "SDIR=scripts\npython3 \"$SDIR/*\"\n",
            "SDIR=scripts\npython3 \"$SDIR/$(basename helper)\"${EXT}\n",
            "python3 \"scripts/$(basename helper)\".${EXT}\n",
            "python3 \"scripts/\"$(basename helper)\"\".py\n",
            "python3 scripts/\"$(basename helper)\"\".py\n",
        )
        for snippet in snippets:
            rules = [dict(r) for r in self.rules]
            for rule in rules:
                if rule["name"] == "annotate_genes":
                    rule["shell"] = rule["shell"].rstrip() + "\n" + snippet
            errors = self._errors(rules)
            self.assertTrue(errors, (snippet, errors))
            self.assertTrue(any(
                "unresolved dynamic script" in e
                or "references undeclared script" in e for e in errors),
                (snippet, errors))

    def test_non_script_expansions_and_literals_not_flagged(self):
        safe_snippets = (
            "# python3 scripts/$(basename helper).py\n",
            "echo \"$(date +%Y).log\"\n",
            "echo \"$(basename helper).py\"\n",
            "echo \"$OUT/$(date +%Y).log\"\n",
            "echo scripts/README.md\n",
            "echo 'scripts/README.md'\n",
            "scripts_dir=$(pwd)\n",
            "echo \"$(uname -r).txt\"\n",
            "echo scripts_dir=/tmp/scripts/data.txt\n",
        )
        for snippet in safe_snippets:
            rules = [dict(r) for r in self.rules]
            for rule in rules:
                if rule["name"] == "annotate_genes":
                    rule["shell"] = rule["shell"].rstrip() + "\n" + snippet
            errors = self._errors(rules)
            self.assertEqual(errors, [], (snippet, errors))
        # A quoted literal script path normalizes to a literal reference (not
        # an unresolved dynamic path); annotate_genes must declare it.
        resolved, dynamic = shell_script_refs(
            'python3 scripts/"export_config.py"\n')
        self.assertIn("scripts/export_config.py", resolved)
        self.assertEqual(dynamic, set())
        # Quoted/adjacent literal concatenation resolves literally; quoted
        # dynamic tails with a suffix are flagged instead.
        resolved, dynamic = shell_script_refs(
            'SDIR=scripts\npython3 "$SDIR/ucsc_hub".py\n')
        self.assertIn("scripts/ucsc_hub.py", resolved)
        self.assertEqual(dynamic, set())
        resolved, dynamic = shell_script_refs(
            'python3 "scripts/$(basename ucsc_hub)".py\n')
        self.assertEqual(resolved, set())
        self.assertTrue(dynamic)

    def test_mutation_dynamic_tail_detection_disabled_detected(self):
        source = Path(__file__).read_text()
        old = "    dynamic.update(dynamic_paths)\n"
        self.assertEqual(source.count(old), 1)
        mutant_source = source.replace(
            old, "    pass  # MUTANT: dynamic path-tail detection disabled\n", 1)
        mutant = _load_module_from_source(mutant_source,
                                          "script_linking_detection_mutant")
        for snippet in (
                "python3 scripts/$(basename helper).py\n",
                "python3 scripts/`echo helper`.py\n",
                "python3 \"scripts/$(basename helper)\".py\n",
                "python3 scripts/?.py\n",
                "python3 scripts/helper.p?\n",
                "python3 scripts/helper.*\n",
                "python3 scripts/[ab].py\n",
                "python3 scripts/${HELPER_NAME}.py\n",
                "H=helper.py\npython3 scripts/$H\n",
                "SDIR=scripts\npython3 \"$SDIR/$(basename helper).py\"\n",
                "SDIR=scripts\npython3 \"$SDIR/$(basename ucsc_hub)\"\n"):
            _, original_dynamic = shell_script_refs(snippet)
            self.assertTrue(original_dynamic, snippet)
            _, mutant_dynamic = mutant.shell_script_refs(snippet)
            self.assertEqual(mutant_dynamic, set(), snippet)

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
