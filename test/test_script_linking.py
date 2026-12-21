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
_SCRIPT_EXT_RE = re.compile(r"\.(?:py|sh|R|r|pl|rb|awk)(?![A-Za-z0-9_])")
_SCRIPT_EXT_END_RE = re.compile(r"\.(?:py|sh|R|r|pl|rb|awk)$")
_PLAIN_SCRIPT_RE = re.compile(
    r"(?:\./)?scripts/[A-Za-z0-9_./-]+\.(?:py|sh|R|r|pl|rb|awk)")
_SCRIPT_PREFIX_RE = re.compile(r"(?<![A-Za-z0-9_.-])(?:\./)?scripts/")
_VAR_PREFIX_RE = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?/")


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


def _consume_bracket_glob(text, start):
    """Consume a shell glob bracket expression [...] starting at '['."""
    i = start + 1
    if i < len(text) and text[i] in "!^":
        i += 1
    if i < len(text) and text[i] == "]":
        i += 1
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if (text[i] == "[" and i + 1 < len(text)
                and text[i + 1] in ":.="):
            close = text.find(text[i + 1] + "]", i + 2)
            if close != -1:
                i = close + 2
                continue
        if text[i] == "]":
            return i + 1
        if text[i].isspace():
            return start + 1
        i += 1
    return start + 1


def _consume_var(text, start):
    i = start + 1
    if i >= len(text):
        return i
    if text[i].isalpha() or text[i] == "_":
        i += 1
        while i < len(text) and (text[i].isalnum() or text[i] == "_"):
            i += 1
    elif text[i].isdigit():
        while i < len(text) and text[i].isdigit():
            i += 1
    else:
        i += 1
    return i


def _quote_states(text):
    """Shell quote context before each character (None, single, double)."""
    states = [None] * (len(text) + 1)
    i = 0
    quote = None
    while i < len(text):
        states[i] = quote
        ch = text[i]
        if quote is None:
            if ch == "\\":
                i += 2
                continue
            if ch in ("'", '"'):
                quote = ch
                i += 1
                continue
            if ch == "`":
                end = _consume_backtick(text, i)
                _fill_inner_states(text, states, i + 1, end - 1)
                i = end
                continue
            if ch == "$" and i + 1 < len(text) and text[i + 1] in "({":
                end = (_consume_command_sub(text, i)
                       if text[i + 1] == "(" else _consume_brace(text, i))
                _fill_inner_states(text, states, i + 2, end - 1)
                i = end
                continue
            i += 1
            continue
        if quote == "'":
            if ch == "'":
                quote = None
            i += 1
            continue
        # double quote
        if ch == "\\":
            i += 2
            continue
        if ch == '"':
            quote = None
            i += 1
            continue
        if ch == "$" and i + 1 < len(text) and text[i + 1] in "({":
            end = (_consume_command_sub(text, i)
                   if text[i + 1] == "(" else _consume_brace(text, i))
            _fill_inner_states(text, states, i + 2, end - 1)
            i = end
            continue
        if ch == "`":
            end = _consume_backtick(text, i)
            _fill_inner_states(text, states, i + 1, end - 1)
            i = end
            continue
        i += 1
    states[len(text)] = quote
    return states


def _fill_inner_states(text, states, start, end):
    if start >= end:
        return
    inner = _quote_states(text[start:end])
    for offset, value in enumerate(inner):
        if start + offset < len(states):
            states[start + offset] = value


def _consume_dynamic(text, j):
    """Consume a shell expansion/quote construct at j; return new index."""
    ch = text[j]
    nxt = text[j + 1] if j + 1 < len(text) else ""
    if ch == "\\":
        return min(len(text), j + 2)
    if ch == "`":
        return _consume_backtick(text, j)
    if ch == "$" and nxt == "(":
        return _consume_command_sub(text, j)
    if ch == "$" and nxt == "{":
        return _consume_brace(text, j)
    if ch == "$":
        return _consume_var(text, j)
    return j + 1


def _parse_path_tail(text, start, prefix, states):
    """Parse a shell path expression from start, including nested expansions."""
    buf = [prefix]
    j = start
    n = len(text)
    outer = states[start] if start < len(states) else None
    local = None
    while j < n:
        ch = text[j]
        if outer == "'":
            if ch == "'" or ch.isspace():
                break
            buf.append(ch)
            j += 1
            continue
        if outer == '"':
            if ch == "\\":
                step = min(n, j + 2)
                buf.append(text[j:step])
                j = step
                continue
            if ch == '"' or ch.isspace():
                break
            if ch in "$`":
                end = _consume_dynamic(text, j)
                buf.append(text[j:end])
                j = end
                continue
            buf.append(ch)
            j += 1
            continue
        if local == "'":
            if ch.isspace():
                break
            buf.append(ch)
            if ch == "'":
                local = None
            j += 1
            continue
        if local == '"':
            if ch == "\\":
                step = min(n, j + 2)
                buf.append(text[j:step])
                j = step
                continue
            if ch.isspace():
                break
            if ch == '"':
                buf.append(ch)
                local = None
                j += 1
                continue
            if ch in "$`":
                end = _consume_dynamic(text, j)
                buf.append(text[j:end])
                j = end
                continue
            buf.append(ch)
            j += 1
            continue
        # top level inside path expression
        if ch in ("'", '"'):
            local = ch
            buf.append(ch)
            j += 1
            continue
        if ch in "$`":
            end = _consume_dynamic(text, j)
            buf.append(text[j:end])
            j = end
            continue
        if ch == "\\":
            step = min(n, j + 2)
            buf.append(text[j:step])
            j = step
            continue
        if ch == "[":
            end = _consume_bracket_glob(text, j)
            buf.append(text[j:end])
            j = end
            continue
        if ch in "*?":
            buf.append(ch)
            j += 1
            continue
        if ch.isalnum() or ch in "_./-":
            buf.append(ch)
            j += 1
            continue
        break
    return "".join(buf)


def _plain_script_path(expr):
    unquoted = re.sub(r"[\"']", "", expr)
    if re.search(r"[\\$`*?\[\]\s]", unquoted):
        return None
    if _PLAIN_SCRIPT_RE.fullmatch(unquoted):
        return unquoted[2:] if unquoted.startswith("./") else unquoted
    return None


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
        end = _consume_var(expr, start)
    elif expr[start] == "`":
        end = _consume_backtick(expr, start)
    else:
        return False
    return end == len(expr)


def _looks_like_script_path(expr):
    if _SCRIPT_EXT_END_RE.search(expr):
        return True
    if _is_dynamic_extension(expr):
        return True
    if ("$" in expr or "`" in expr) and _SCRIPT_EXT_RE.search(expr):
        return True
    return False


def _scan_script_paths(clean, var_dirs):
    """Return (literal_refs, dynamic_refs) including nested path tails."""
    literal = set()
    dynamic = set()
    states = _quote_states(clean)
    for match in _SCRIPT_PREFIX_RE.finditer(clean):
        expr = _parse_path_tail(clean, match.end(), match.group(0), states)
        plain = _plain_script_path(expr)
        if plain is not None:
            literal.add(plain)
        elif _looks_like_script_path(expr):
            dynamic.add(expr)
    for match in _VAR_PREFIX_RE.finditer(clean):
        var = match.group(1)
        tail = _parse_path_tail(clean, match.end(), "", states)
        expr = match.group(0) + tail
        tail_plain = _plain_script_path("scripts/" + tail) if tail else None
        if var in var_dirs and tail_plain is not None:
            literal.add(var_dirs[var] + "/" + tail_plain[len("scripts/"):])
        elif _looks_like_script_path(expr):
            dynamic.add(expr)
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
        )
        for snippet in snippets:
            rules = [dict(r) for r in self.rules]
            for rule in rules:
                if rule["name"] == "annotate_genes":
                    rule["shell"] = rule["shell"].rstrip() + "\n" + snippet
            errors = self._errors(rules)
            self.assertTrue(any("unresolved dynamic script" in e for e in errors),
                            (snippet, errors))

    def test_non_script_expansions_and_literals_not_flagged(self):
        safe_snippets = (
            "# python3 scripts/$(basename helper).py\n",
            "echo \"$(date +%Y).log\"\n",
            "echo \"$(basename helper).py\"\n",
            "echo scripts/$(date +%Y).log\n",
            "echo scripts/data.$(date).log\n",
            "echo scripts/README.md\n",
            "echo scripts/${YEAR}/data.txt\n",
            "printf '%s\\n' scripts/$(date)\n",
            "scripts_dir=$(pwd)\n",
            "echo \"$(uname -r).txt\"\n",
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
                "python3 scripts/?.py\n",
                "python3 scripts/[ab].py\n",
                "python3 scripts/${HELPER_NAME}.py\n",
                "SDIR=scripts\npython3 \"$SDIR/$(basename helper).py\"\n"):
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
