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


_ASSIGN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.S)
_NON_SCRIPT_EXT_END_RE = re.compile(
    r"\.(?:log|txt|md|markdown|tsv|csv|json|ya?ml|toml|ini|cfg|conf|"
    r"bed|bedgraph|bw|bigwig|bam|bai|sam|cram|fasta|fa|fna|fq|fastq|"
    r"gz|bz2|xz|tar|zip|pdf|png|svg|jpg|jpeg|html|htm|xml|out|tmp|dat)$",
    re.I)
_PYTHON_RE = re.compile(
    r"^(?:python(?:\d+(?:\.\d+)*)?|pypy(?:\d+(?:\.\d+)*)?)$")
_SHELL_NAMES = {"bash", "sh", "zsh", "dash", "ksh", "mksh", "ash",
                "source", "."}
_EVAL_INTERPRETERS = {"perl", "ruby", "node", "nodejs", "php", "lua",
                      "luajit", "julia"}
_AWK_INTERPRETERS = {"awk", "gawk", "mawk", "nawk", "busyboxawk"}
_SHELL_PREFIX_WORDS = {
    "if", "then", "else", "elif", "fi", "for", "do", "done", "while",
    "until", "case", "esac", "in", "{", "}", "!", "function", "select",
    "time", "exec", "command", "builtin", "nohup",
}


def _normalize_word(word):
    """Remove shell quote characters for option/name comparisons."""
    return re.sub(r"[\"']", "", word)


def _has_dynamic_marker(text):
    return bool(re.search(r"[\\$`*?\[\]{}]", text))


def _restore_placeholders(text, placeholders):
    if placeholders:
        for ph in sorted(placeholders, key=len, reverse=True):
            text = text.replace(ph, placeholders[ph])
    return text


def _shell_tokens(clean):
    """Tokenize shell text into ('word', raw) and separator tokens."""
    tokens = []
    buf = []
    i = 0
    n = len(clean)

    def flush():
        if buf:
            tokens.append(("word", "".join(buf)))
            buf.clear()

    while i < n:
        ch = clean[i]
        if ch == "\\" and i + 1 < n and clean[i + 1] == "\n":
            i += 2
            continue
        if ch.isspace():
            flush()
            if ch == "\n":
                tokens.append(("sep", "\n"))
            i += 1
            continue
        if ch in "();|":
            flush()
            tokens.append(("sep", ch))
            i += 1
            continue
        if ch == "&":
            if i + 1 < n and clean[i + 1] == ">":
                flush()
                tokens.append(("redir", True))
                i += 2
                continue
            flush()
            tokens.append(("sep", "&"))
            i += 1
            continue
        if ch in "<>":
            if buf and "".join(buf).isdigit():
                buf.clear()
            else:
                flush()
            i += 1
            while i < n and clean[i] in "<>":
                i += 1
            if i < n and clean[i] == "&":
                i += 1
                while i < n and clean[i].isdigit():
                    i += 1
                tokens.append(("redir", False))
            else:
                tokens.append(("redir", True))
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
        buf.append(ch)
        i += 1
    flush()
    return tokens


def _shell_commands(clean):
    """Return command token lists, skipping redirection targets."""
    commands = []
    current = []
    skip_next = False
    for kind, value in _shell_tokens(clean):
        if kind == "word":
            if skip_next:
                skip_next = False
                continue
            current.append(value)
        elif kind == "redir":
            skip_next = bool(value)
        else:
            if current:
                commands.append(current)
                current = []
    if current:
        commands.append(current)
    return commands


def _literal_assignment_value(rhs):
    text = _normalize_word(rhs)
    if "\n" in text or re.search(r"[\\$`*?\[\]{}]", text):
        return None
    return text


def _expand_preview(raw, assignments, placeholders):
    """Best-effort literal expansion of a shell word for error messages."""
    out = []
    i = 0
    n = len(raw)
    quote = None
    while i < n:
        ch = raw[i]
        if quote == "'":
            if ch == "'":
                quote = None
                i += 1
                continue
            out.append(ch)
            i += 1
            continue
        if quote == '"':
            if ch == "\\":
                if i + 1 < n:
                    out.append(raw[i + 1])
                    i += 2
                else:
                    i += 1
                continue
            if ch == '"':
                quote = None
                i += 1
                continue
        else:
            if ch == "\\":
                if i + 1 < n:
                    out.append(raw[i + 1])
                    i += 2
                else:
                    i += 1
                continue
            if ch in ("'", '"'):
                quote = ch
                i += 1
                continue
        if ch == "$":
            ph = None
            for key in sorted(placeholders, key=len, reverse=True):
                if raw.startswith(key, i):
                    ph = key
                    break
            if ph is not None:
                out.append(placeholders[ph])
                i += len(ph)
                continue
            if i + 1 < n and raw[i + 1] == "{":
                end = _consume_brace(raw, i)
                seg = raw[i:end]
                match = re.fullmatch(
                    r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", seg)
                if match and match.group(1) in assignments:
                    out.append(assignments[match.group(1)])
                else:
                    out.append(seg)
                i = end
                continue
            if i + 1 < n and (raw[i + 1].isalpha() or raw[i + 1] == "_"):
                j = i + 2
                while j < n and (raw[j].isalnum() or raw[j] == "_"):
                    j += 1
                name = raw[i + 1:j]
                if name in assignments:
                    out.append(assignments[name])
                else:
                    out.append(raw[i:j])
                i = j
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _literal_normalized(raw):
    """Return a quote-stripped path if raw has no expansion/glob, else None."""
    out = []
    i = 0
    n = len(raw)
    quote = None
    while i < n:
        ch = raw[i]
        if quote == "'":
            if ch == "'":
                quote = None
                i += 1
                continue
            if ch in "$`*?[]{}":
                return None
            out.append(ch)
            i += 1
            continue
        if quote == '"':
            if ch == '"':
                quote = None
                i += 1
                continue
            if ch == "\\":
                if i + 1 < n and raw[i + 1] in '$`"\\\n':
                    out.append(raw[i + 1])
                    i += 2
                    continue
                return None
            if ch in "$`*?[]{}":
                return None
            out.append(ch)
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch == "\\":
            if i + 1 < n:
                out.append(raw[i + 1])
                i += 2
                continue
            return None
        if ch in "$`*?[]{}":
            return None
        if ch.isspace():
            return None
        out.append(ch)
        i += 1
    if quote is not None:
        return None
    return "".join(out)


def _normalize_script_path(path):
    path = re.sub(r"/{2,}", "/", path)
    while path.startswith("./"):
        path = path[2:]
    if "/scripts/" in path:
        path = "scripts/" + path.split("/scripts/", 1)[1]
    return path


def _is_script_path(path):
    return (path.startswith("scripts/")
            or bool(_SCRIPT_EXT_END_RE.search(path)))


def _check_script_arg(raw, assignments, placeholders, literal, dynamic):
    lit = _literal_normalized(raw)
    if lit is not None:
        path = _normalize_script_path(lit)
        if path != "-" and _is_script_path(path):
            literal.add(path)
        return
    display = _restore_placeholders(_normalize_word(raw), placeholders)
    preview = _expand_preview(raw, assignments, placeholders)
    if preview != display:
        dynamic.add("{} (expands to {})".format(display, preview))
    else:
        dynamic.add(display)
    # Dynamic arguments stay purely dynamic/unresolved; do not resolve a
    # best-effort preview into a literal reference (which would mask the
    # dynamic failure when the target happens to be missing).


def _python_script_args(args):
    i = 0
    while i < len(args):
        opt = _normalize_word(args[i])
        if opt == "--":
            i += 1
            break
        if opt == "-":
            return []
        if opt.startswith("-"):
            if opt in ("-c", "-m") or opt.startswith("-c") or opt.startswith("-m"):
                return []
            if opt in ("-W", "-X", "--check-hash-based-pycs"):
                i += 2
                continue
            i += 1
            continue
        break
    if i < len(args) and _normalize_word(args[i]) != "-":
        return [args[i]]
    return []


def _shell_script_args(args):
    i = 0
    while i < len(args):
        opt = _normalize_word(args[i])
        if opt == "--":
            i += 1
            break
        if opt == "-":
            return []
        if opt.startswith("-") and opt != "-":
            if not opt.startswith("--") and "c" in opt[1:]:
                return []
            if opt == "--command" or opt.startswith("--command="):
                return []
            if opt in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
                i += 2
                continue
            if not opt.startswith("--") and "o" in opt[1:]:
                i += 2
                continue
            i += 1
            continue
        break
    if i < len(args) and _normalize_word(args[i]) != "-":
        return [args[i]]
    return []


def _rscript_script_args(args):
    i = 0
    while i < len(args):
        raw = args[i]
        opt = _normalize_word(raw)
        if opt == "--":
            i += 1
            break
        if opt == "-":
            return []
        if (opt in ("-e", "--expr") or opt.startswith("--expr=")
                or (opt.startswith("-e") and not opt.startswith("--"))):
            return []
        if opt.startswith("--file="):
            value = raw.split("=", 1)[1]
            return [value] if value else []
        if opt.startswith("-"):
            if opt in ("--default-packages", "--encoding"):
                i += 2
                continue
            i += 1
            continue
        break
    if i < len(args) and _normalize_word(args[i]) != "-":
        return [args[i]]
    return []


def _eval_script_args(name, args):
    i = 0
    while i < len(args):
        raw = args[i]
        opt = _normalize_word(raw)
        if opt == "--":
            i += 1
            break
        if opt == "-":
            return []
        if opt.startswith("-") and opt != "-":
            if opt in ("-e", "--eval", "--print"):
                return []
            if name == "node" and opt == "-p":
                return []
            if name == "perl" and opt == "-E":
                return []
            if (opt.startswith("-e") and not opt.startswith("--")) or (
                    opt.startswith("--eval=") or opt.startswith("--print=")):
                return []
            if name == "ruby" and opt.startswith("-E"):
                if opt == "-E":
                    i += 2
                else:
                    i += 1
                continue
            if not opt.startswith("--") and (
                    "e" in opt[1:]
                    or (name == "perl" and "E" in opt[1:])):
                return []
            if name == "php" and opt.startswith("-r"):
                return []
            if opt in ("-I", "-r", "-C", "-M", "-m", "-o",
                       "--require", "--loader", "--import"):
                i += 2
                continue
            if opt in ("-F", "-T") and name == "ruby":
                i += 2
                continue
            if opt in ("-d", "-c", "-z") and name == "php":
                i += 2
                continue
            if opt.startswith("--require=") or opt.startswith("--loader="):
                i += 1
                continue
            i += 1
            continue
        break
    if i < len(args) and _normalize_word(args[i]) != "-":
        return [args[i]]
    return []


def _awk_script_args(args):
    files = []
    i = 0
    while i < len(args):
        raw = args[i]
        opt = _normalize_word(raw)
        if opt == "--":
            break
        if opt == "-f":
            if i + 1 < len(args):
                files.append(args[i + 1])
            i += 2
            continue
        if opt.startswith("-f") and len(opt) > 2:
            files.append(raw[2:])
            i += 1
            continue
        if opt in ("-v", "-F", "-i", "-l", "-E"):
            i += 2
            continue
        if opt.startswith("-") and opt != "-":
            i += 1
            continue
        break
    return files


def _interpreter_kind(command):
    base = command.rsplit("/", 1)[-1]
    if _PYTHON_RE.match(base):
        return "python"
    low = base.lower()
    if low in _SHELL_NAMES:
        return "shell"
    if low == "rscript":
        return "rscript"
    if low in _EVAL_INTERPRETERS:
        return "eval:" + low
    if low in _AWK_INTERPRETERS:
        return "awk"
    return None


def _script_file_args(kind, args):
    if kind == "python":
        return _python_script_args(args)
    if kind == "shell":
        return _shell_script_args(args)
    if kind == "rscript":
        return _rscript_script_args(args)
    if kind == "awk":
        return _awk_script_args(args)
    if kind and kind.startswith("eval:"):
        return _eval_script_args(kind.split(":", 1)[1], args)
    return []


def _shell_c_code(args):
    """Return the raw code argument of a shell -c invocation, if any."""
    i = 0
    while i < len(args):
        opt = _normalize_word(args[i])
        if opt in ("-", "--"):
            return None
        if opt.startswith("-") and opt != "-":
            if not opt.startswith("--") and "c" in opt[1:]:
                if i + 1 < len(args):
                    return args[i + 1]
                return None
            if opt in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
                i += 2
                continue
            if not opt.startswith("--") and "o" in opt[1:]:
                i += 2
                continue
            i += 1
            continue
        return None
    return None


def _decode_shell_literal(raw):
    """Decode one outer shell word's quotes/escapes into code text."""
    out = []
    i = 0
    n = len(raw)
    quote = None
    while i < n:
        ch = raw[i]
        if quote == "'":
            if ch == "'":
                quote = None
                i += 1
                continue
            out.append(ch)
            i += 1
            continue
        if quote == '"':
            if ch == '"':
                quote = None
                i += 1
                continue
            if ch == "\\" and i + 1 < n and raw[i + 1] in '$`"\\\n':
                out.append(raw[i + 1])
                i += 2
                continue
            out.append(ch)
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            out.append(raw[i + 1])
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _strip_command_prefixes(command):
    idx = 0
    while idx < len(command):
        raw = command[idx]
        norm = _normalize_word(raw)
        if norm in _SHELL_PREFIX_WORDS:
            idx += 1
            continue
        if _ASSIGN_RE.match(raw):
            idx += 1
            continue
        if norm in ("env", "sudo", "timeout"):
            idx += 1
            if norm == "timeout" and idx < len(command):
                nxt = _normalize_word(command[idx])
                if not nxt.startswith("-"):
                    idx += 1
            while idx < len(command):
                nxt = _normalize_word(command[idx])
                if nxt.startswith("-") or (
                        norm == "env" and _ASSIGN_RE.match(command[idx])):
                    if nxt in ("-u", "-C", "-S", "--unset", "--chdir"):
                        idx += 2
                    else:
                        idx += 1
                    continue
                break
            continue
        break
    return command[idx:]


def _is_direct_script_path(path):
    if _NON_SCRIPT_EXT_END_RE.search(path):
        return False
    return (path.startswith("scripts/") or "/scripts/" in path
            or bool(_SCRIPT_EXT_END_RE.search(path)))


def _direct_script_like(text):
    if _NON_SCRIPT_EXT_END_RE.search(text):
        return False
    return ("scripts/" in text or "/scripts/" in text
            or ("/" in text and bool(_SCRIPT_EXT_END_RE.search(text))))


def _check_direct_command(raw, assignments, placeholders, literal, dynamic):
    lit = _literal_normalized(raw)
    if lit is not None:
        path = _normalize_script_path(lit)
        if _is_direct_script_path(path):
            literal.add(path)
        return
    display = _restore_placeholders(_normalize_word(raw), placeholders)
    preview = _expand_preview(raw, assignments, placeholders)
    if not (_direct_script_like(display) or _direct_script_like(preview)):
        return
    if preview != display:
        dynamic.add("{} (expands to {})".format(display, preview))
    else:
        dynamic.add(display)
    # As with interpreter arguments, dynamic command words are reported
    # as unresolved only and never converted to a literal reference.


def _analyze_command(command, assignments, placeholders, literal, dynamic,
                     nested=None):
    command = _strip_command_prefixes(command)
    if not command:
        return
    raw_cmd = command[0]
    norm_cmd = _normalize_word(raw_cmd)
    kind = _interpreter_kind(norm_cmd)
    if kind is None and _has_dynamic_marker(raw_cmd):
        preview_cmd = _normalize_word(
            _expand_preview(raw_cmd, assignments, placeholders))
        kind = _interpreter_kind(preview_cmd)
    if kind is not None:
        for arg in _script_file_args(kind, command[1:]):
            _check_script_arg(arg, assignments, placeholders,
                              literal, dynamic)
        if kind == "shell" and nested is not None:
            code = _shell_c_code(command[1:])
            if code is not None:
                decoded = _decode_shell_literal(code)
                if decoded.strip():
                    nested(decoded)
        return
    if norm_cmd == "eval" and nested is not None:
        decoded = " ".join(
            _decode_shell_literal(arg) for arg in command[1:])
        if decoded.strip():
            nested(decoded)
        return
    _check_direct_command(raw_cmd, assignments, placeholders,
                          literal, dynamic)


def _scan_script_paths(clean):
    """Return (literal_refs, dynamic_refs) for shell script invocations.

    Interpreter commands (python/python3/bash/sh/Rscript/perl/node/ruby/awk
    -f/etc.) require their positional script-file argument (respecting -c/-m/
    -e inline semantics and awkward -f rules) to be a fully literal path that
    resolves to a declared rule input script. Any expansion, glob, quote-
    adjacent splice, variable-carried basename/extension, or unresolved
    assignment-derived content in that positional argument is unresolved
    dynamic, fail-closed. Direct executable script-path command words are
    checked the same way. Non-script tool options/arguments and data globs
    are ignored, so e.g. --outdir $OUT/--threads $T do not false-positive.
    """
    literal = set()
    dynamic = set()
    assignments = {}

    def scan(text):
        substitutions = []
        masked, placeholders = _mask_substitutions(text, substitutions)
        commands = _shell_commands(masked)
        for command in commands:
            for word in command:
                match = _ASSIGN_RE.match(word)
                if match:
                    value = _literal_assignment_value(match.group(2))
                    if value is not None:
                        assignments[match.group(1)] = value
        for command in commands:
            _analyze_command(command, assignments, placeholders,
                             literal, dynamic, nested=scan)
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
    literal_paths, dynamic_paths = _scan_script_paths(clean)
    refs.update(literal_paths)
    dynamic.update(dynamic_paths)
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
            "cat scripts/README.md\n",
            "scripts_dir=$(pwd)\n",
            "echo \"$(uname -r).txt\"\n",
            "echo scripts_dir=/tmp/scripts/data.txt\n",
            "python3 -c \"print('ok')\"\n",
            "python3 -m json.tool\n",
            "bash -c \"echo ok\"\n",
            "Rscript -e \"cat(1)\"\n",
            "perl -e \"print 1\"\n",
            "node -e \"console.log(1)\"\n",
            "awk -F'\\t' '{print $1}' data.tsv\n",
            "awk -v x=\"$x\" '{print $1}' data.tsv\n",
            "tool --outdir $OUT --threads $T data/*.bam\n",
            "python3 scripts/annotate_genes.py "
            "--outdir $OUT --threads $T data/*.bam\n",
            "python3 scripts/annotate_genes.py "
            "--outdir scripts/$(date).log\n",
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
        # Fully literal quote-adjacent concatenation resolves. Any shell
        # expansion in the interpreter script argument is fail-closed dynamic
        # even when a tracked assignment gives a recognizable preview.
        resolved, dynamic = shell_script_refs(
            'python3 scripts/"export_config.py"\n')
        self.assertIn("scripts/export_config.py", resolved)
        self.assertEqual(dynamic, set())
        resolved, dynamic = shell_script_refs(
            'SDIR=scripts\npython3 "$SDIR/ucsc_hub".py\n')
        self.assertEqual(resolved, set())
        self.assertTrue(dynamic)
        self.assertTrue(any("scripts/ucsc_hub.py" in d for d in dynamic),
                        dynamic)
        resolved, dynamic = shell_script_refs(
            'python3 "scripts/$(basename ucsc_hub)".py\n')
        self.assertEqual(resolved, set())
        self.assertTrue(dynamic)

    def test_fail_closed_interpreter_script_arguments_round3(self):
        import tempfile
        with tempfile.TemporaryDirectory(prefix="script-link-r3-") as td:
            root = Path(td)
            (root / "scripts").mkdir()
            (root / "scripts/helper.py").write_text("print(1)\n")
            (root / "scripts/helper.sh").write_text("echo 1\n")
            (root / "scripts/helper.R").write_text("cat(1)\n")
            (root / "scripts/helper.pl").write_text("print 1;\n")
            (root / "scripts/helper.awk").write_text("{print $1}\n")

            dynamic_snippets = (
                # tracked trailing-slash scripts dir + concatenation
                "SDIR=scripts/; python3 ${SDIR}helper.py\n",
                'SDIR=scripts/; python3 ${SDIR}"helper.py"\n',
                'SDIR=scripts/; python3 "${SDIR}helper".py\n',
                'SDIR=scripts/; python3 "${SDIR}helper".py\n',
                'SDIR=scripts/; python3 "${SDIR}$(basename helper).py"\n',
                'SDIR="scripts/"; python3 ${SDIR}helper.py\n',
                'SDIR="scripts/"; python3 "${SDIR}helper.py"\n',
                # variable-carried path prefix + appended extension
                "P=scripts/helper; python3 $P.py\n",
                'P=scripts/helper; python3 "$P".py\n',
                "P=scripts/helper; python3 ${P}.py\n",
                'P=scripts/helper; python3 "$P.py"\n',
                "P=scripts/helper; EXT=py; python3 $P.$EXT\n",
                'P=scripts/helper; EXT=py; python3 "$P"."$EXT"\n',
                # tracked dir + basename variables / quoted splices
                "D=scripts; N=helper; python3 ${D}/${N}.py\n",
                'D=scripts; N=helper; python3 "${D}/${N}.py"\n',
                'SDIR=scripts/; N=helper; python3 "${SDIR}${N}.py"\n',
                'SDIR=scripts/; python3 "${SDIR}$(printf %s helper).py"\n',
                'python3 "scripts/$(basename helper).py"\n',
                'python3 scripts/"$(basename helper)".py\n',
                'python3 scripts/"${NAME}".py\n',
                'python3 scripts/${NAME:-helper}.py\n',
                # other interpreters, options before the positional script
                "bash scripts/${NAME}.sh\n",
                "bash -euo pipefail scripts/${NAME}.sh\n",
                "bash -O extglob scripts/${NAME}.sh\n",
                "ruby -E UTF-8 scripts/${NAME}.rb\n",
                "perl -p scripts/${NAME}.pl\n",
                "Rscript scripts/${NAME}.R\n",
                "Rscript --vanilla scripts/${NAME}.R\n",
                "perl scripts/${NAME}.pl\n",
                "node scripts/${NAME}.js\n",
                "awk -f scripts/${NAME}.awk\n",
                "python3 -u scripts/${NAME}.py\n",
                "python3 -W ignore scripts/${NAME}.py\n",
                # direct executable command word
                "SDIR=scripts/; ${SDIR}helper.py --x\n",
                "P=scripts/helper; $P.py --x\n",
                # nested shell -c code is recursively analyzed
                "bash -c 'python3 scripts/${NAME}.py'\n",
                "bash -c \"python3 scripts/$(basename helper).py\"\n",
                "sh -c 'SDIR=scripts/; python3 ${SDIR}helper.py'\n",
                "bash -euo pipefail -c 'python3 scripts/$P.py'\n",
                "eval 'python3 scripts/${NAME}.py'\n",
                "eval 'SDIR=scripts/; python3 ${SDIR}helper.py'\n",
            )
            for snippet in dynamic_snippets:
                resolved, dynamic = shell_script_refs(
                    snippet, root / "scripts")
                self.assertTrue(dynamic, (snippet, resolved, dynamic))
                rule = {"name": "r", "shell": snippet,
                        "input": ["scripts/helper.py"]}
                errors = script_linking_errors([rule], root / "scripts")
                self.assertTrue(any("unresolved dynamic" in e for e in errors),
                                (snippet, errors))

            safe_snippets = (
                "python3 scripts/helper.py --outdir $OUT --threads $T "
                "data/*.bam\n",
                "python3 scripts/helper.py --outdir scripts/$(date).log\n",
                "python3 scripts/helper.py extra.$(date +%Y).log\n",
                "bash scripts/helper.sh --flag $FLAG\n",
                "Rscript scripts/helper.R --arg $ARG\n",
                "perl scripts/helper.pl -- arg\n",
                "awk -f scripts/helper.awk data/*.tsv\n",
                "tool --outdir $OUT --threads $T data/*.bam\n",
                "cat scripts/README.md\n",
                "python3 -c 'print(\"$(not a script)\")'\n",
                "bash -c 'echo scripts/README.md is data'\n",
                "bash -c 'python3 -c \"print(1)\"'\n",
                "perl -ne 'print if /x/' data.txt\n",
                "perl -pe 's/a/b/' data.txt\n",
                "php -r 'echo 1;'\n",
                "node -p '1+1'\n",
                "ruby -E UTF-8 -e 'puts 1'\n",
                "eval 'echo scripts/README.md is data'\n",
                "eval \"$(date +%Y).log\"\n",
            )
            for snippet in safe_snippets:
                resolved, dynamic = shell_script_refs(
                    snippet, root / "scripts")
                self.assertEqual(dynamic, set(), (snippet, resolved, dynamic))
                if "scripts/helper." in snippet and not snippet.startswith(
                        ("tool ", "cat ", "python3 -c", "bash -c")):
                    self.assertTrue(resolved, (snippet, resolved))

            resolved, dynamic = shell_script_refs(
                "python3 scripts/helper.py --outdir $OUT\n",
                root / "scripts")
            self.assertEqual(resolved, {"scripts/helper.py"})
            self.assertEqual(dynamic, set())

            # Direct non-script / non-script-extension tokens remain safe;
            # only interpreter script arguments and direct script-like
            # command words are fail-closed.
            for snippet in (
                    "scripts/README.md\n",
                    '"scripts/README.md"\n',
                    "scripts/$(date).log\n",
                    "scripts/data.$(date).log\n",
                    "scripts/${YEAR}/data.txt\n",
                    "scripts/*.log\n",
                    "scripts/[ab].txt\n",
                    "$(date).log\n",
                    "$OUT/$(date).log\n",
                    '"$(basename helper).py"\n',
                    "scripts_dir=$(pwd)\n"):
                resolved, dynamic = shell_script_refs(
                    snippet, root / "scripts")
                self.assertEqual((resolved, dynamic), (set(), set()),
                                 (snippet, resolved, dynamic))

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
                "SDIR=scripts\npython3 \"$SDIR/$(basename ucsc_hub)\"\n",
                "SDIR=scripts/; python3 ${SDIR}helper.py\n",
                "SDIR=scripts/; python3 \"${SDIR}helper\".py\n",
                "SDIR=scripts/; python3 "
                "\"${SDIR}$(basename helper).py\"\n",
                "SDIR=\"scripts/\"; python3 ${SDIR}helper.py\n",
                "P=scripts/helper; python3 $P.py\n",
                "P=scripts/helper; python3 \"$P\".py\n",
                "P=scripts/helper; python3 ${P}.py\n",
                "P=scripts/helper; EXT=py; python3 $P.$EXT\n",
                "D=scripts; N=helper; python3 ${D}/${N}.py\n",
                "SDIR=scripts/; ${SDIR}helper.py\n",
                "P=scripts/helper; $P.py\n",
                "bash -c 'python3 scripts/${NAME}.py'\n",
                "sh -c 'SDIR=scripts/; python3 ${SDIR}helper.py'\n",
                "eval 'python3 scripts/${NAME}.py'\n"):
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
