#!/usr/bin/env python3
"""Static guard: every script referenced by a rule shell must be declared as
a rule input so the engine source-links it into external --workdir runs.
Command-aware and fail-closed: interpreter option tables locate positional
script arguments, wrapper prefixes are unwrapped, stdin-fed interpreters
without a script argument fail closed, fully literal tracked scripts-dir
concatenations resolve, and dynamic/glob/interpolation/quote-concatenated or
variable-carried script arguments are unresolved dynamic. Covers shell
comments/quoting, transitive script chains, and mutation sensitivity.
"""
import re
import shlex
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


def _skip_heredoc_bodies(text, i, pending):
    """Advance past heredoc bodies terminated in order by pending delimiters."""
    n = len(text)
    for delimiter, strip_tabs in pending:
        while i < n:
            j = text.find("\n", i)
            if j < 0:
                line = text[i:]
                i = n
            else:
                line = text[i:j]
                i = j + 1
            line = line.rstrip("\r")
            if strip_tabs:
                line = line.lstrip("\t")
            if line == delimiter:
                break
    return i


def _read_heredoc_delimiter(clean, i):
    """Read one shell word after << / <<- as the heredoc delimiter."""
    n = len(clean)
    while i < n and clean[i] in " \t":
        i += 1
    buf = []
    while i < n:
        ch = clean[i]
        if ch in " \t\r\n;|&<>()":
            break
        if ch in ("'", '"'):
            end = _consume_quoted(clean, i, ch)
            buf.append(clean[i:end])
            i = end
            continue
        if ch == "\\" and i + 1 < n:
            buf.append(clean[i:i + 2])
            i += 2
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
    return "".join(buf), i


def _shell_tokens(clean):
    """Tokenize shell text into word/separator/redirection tokens.

    Redirection tokens are ("redir", op, needs_target, is_stdin). Heredoc
    delimiters are consumed and their bodies skipped at the next newline, so
    heredoc contents are never mis-parsed as shell commands.
    """
    tokens = []
    buf = []
    i = 0
    n = len(clean)
    pending_heredocs = []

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
                if pending_heredocs:
                    i = _skip_heredoc_bodies(
                        clean, i + 1, pending_heredocs)
                    pending_heredocs = []
                    continue
            i += 1
            continue
        if ch == "|":
            flush()
            if i + 1 < n and clean[i + 1] == "|":
                tokens.append(("sep", "||"))
                i += 2
            elif i + 1 < n and clean[i + 1] == "&":
                tokens.append(("sep", "|"))
                i += 2
            else:
                tokens.append(("sep", "|"))
                i += 1
            continue
        if ch in "()":
            flush()
            tokens.append(("sep", ch))
            i += 1
            continue
        if ch == ";":
            flush()
            tokens.append(("sep", ";"))
            i += 1
            continue
        if ch == "&":
            if i + 1 < n and clean[i + 1] == ">":
                flush()
                i += 2
                while i < n and clean[i] == ">":
                    i += 1
                tokens.append(("redir", "&>", True, False))
                continue
            flush()
            if i + 1 < n and clean[i + 1] == "&":
                tokens.append(("sep", "&&"))
                i += 2
            else:
                tokens.append(("sep", "&"))
                i += 1
            continue
        if ch in "<>":
            fd_buf = "".join(buf)
            if fd_buf.isdigit():
                buf.clear()
            else:
                flush()
            i += 1
            op_ch = ch
            count = 1
            while i < n and clean[i] == op_ch:
                count += 1
                i += 1
            if op_ch == "<" and count == 2 and i < n and clean[i] == "-":
                count = 2
                i += 1
                raw_delim, i = _read_heredoc_delimiter(clean, i)
                delimiter = _decode_shell_literal(raw_delim)
                pending_heredocs.append((delimiter, True))
                tokens.append(("redir", "<<-", False, True))
                continue
            if op_ch == "<" and count == 2:
                raw_delim, i = _read_heredoc_delimiter(clean, i)
                delimiter = _decode_shell_literal(raw_delim)
                pending_heredocs.append((delimiter, False))
                tokens.append(("redir", "<<", False, True))
                continue
            if op_ch == "<" and count == 3:
                tokens.append(("redir", "<<<", True, True))
                continue
            if i < n and clean[i] == "&":
                i += 1
                if i < n and clean[i] == "-":
                    i += 1
                else:
                    while i < n and clean[i].isdigit():
                        i += 1
                tokens.append(("redir", op_ch + "&", False, False))
                continue
            if op_ch == "<" and count == 1 and i < n and clean[i] == ">":
                i += 1
                tokens.append(("redir", "<>", True, False))
                continue
            if op_ch == ">" and i < n and clean[i] == "|":
                i += 1
                tokens.append(("redir", ">|", True, False))
                continue
            op = op_ch * min(count, 2)
            tokens.append(("redir", op, True, op_ch == "<"))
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


def _shell_command_records(clean):
    """Return (words, stdin_pipe, stdin_redir) records for each command."""
    records = []
    words = []
    stdin_redir = False
    skip_next = False
    pipe_in = False

    def finish(reset_pipe=False):
        nonlocal words, stdin_redir, skip_next, pipe_in
        if words:
            records.append((words, pipe_in, stdin_redir))
        words = []
        stdin_redir = False
        skip_next = False
        if reset_pipe:
            pipe_in = False

    for tok in _shell_tokens(clean):
        kind = tok[0]
        if kind == "word":
            if skip_next:
                skip_next = False
                continue
            words.append(tok[1])
        elif kind == "redir":
            _, op, needs_target, is_stdin = tok
            if is_stdin:
                stdin_redir = True
            if needs_target:
                skip_next = True
        else:
            sep = tok[1]
            if sep == "|":
                if words:
                    records.append((words, pipe_in, stdin_redir))
                words = []
                stdin_redir = False
                skip_next = False
                pipe_in = True
                continue
            if sep in ("\n",) and not words and pipe_in:
                # Newline after a pipe continues the pipeline.
                continue
            finish(reset_pipe=True)
    if words:
        records.append((words, pipe_in, stdin_redir))
    return records


def _shell_commands(clean):
    """Backward-compatible wrapper returning just command word lists."""
    return [words for words, _, _ in _shell_command_records(clean)]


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


def _is_tracked_scripts_dir(value):
    return _normalize_script_path(value.rstrip("/")) == "scripts"


def _resolve_tracked_literal_script(raw, assignments):
    """Resolve a shell word containing only literal text and simple uses of
    fully-literal tracked scripts-directory assignments (VAR=scripts[/] or
    ./scripts[/]), e.g. "$SDIR/helper.py", "${SDIR}helper.py", "$SDIR/name".py.

    Any other expansion, glob, substitution, or unresolved variable returns
    None so the normal fail-closed dynamic path applies.
    """
    out = []
    i = 0
    n = len(raw)
    quote = None
    used = False

    def tracked(name):
        value = assignments.get(name)
        return value is not None and _is_tracked_scripts_dir(value)

    def expand_at(pos, in_double):
        nonlocal used
        if pos + 1 >= n:
            return None
        if raw[pos + 1] == "{":
            end = _consume_brace(raw, pos)
            seg = raw[pos:end]
            match = re.fullmatch(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", seg)
            if not (match and tracked(match.group(1))):
                return None
            out.append(assignments[match.group(1)])
            used = True
            return end
        if raw[pos + 1].isalpha() or raw[pos + 1] == "_":
            j = pos + 2
            while j < n and (raw[j].isalnum() or raw[j] == "_"):
                j += 1
            name = raw[pos + 1:j]
            if not tracked(name):
                return None
            out.append(assignments[name])
            used = True
            return j
        return None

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
            if ch in "`*?[]{}":
                return None
            if ch == "$":
                end = expand_at(i, True)
                if end is None:
                    return None
                i = end
                continue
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
        if ch in "*?[]`{}":
            return None
        if ch == "$":
            end = expand_at(i, False)
            if end is None:
                return None
            i = end
            continue
        if ch.isspace():
            return None
        out.append(ch)
        i += 1
    if quote is not None or not used:
        return None
    return "".join(out)


def _check_script_arg(raw, assignments, placeholders, literal, dynamic):
    lit = _literal_normalized(raw)
    if lit is None:
        lit = _resolve_tracked_literal_script(raw, assignments)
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


def _parse_python_args(args):
    i = 0
    while i < len(args):
        raw = args[i]
        opt = _normalize_word(raw)
        if opt == "--":
            i += 1
            break
        if opt == "-":
            return [], False
        if opt.startswith("-") and opt != "-":
            if opt.startswith("--"):
                name, eq, _ = opt.partition("=")
                if name == "--check-hash-based-pycs":
                    i += 1 if eq else 2
                    continue
                if name in ("--help", "--version"):
                    return [], True
                i += 1
                continue
            cluster = opt[1:]
            pos = 0
            consume_next = False
            inline = False
            while pos < len(cluster):
                ch = cluster[pos]
                if ch in ("c", "m"):
                    inline = True
                    break
                if ch in ("W", "X", "Q"):
                    if pos + 1 < len(cluster):
                        break
                    consume_next = True
                    break
                pos += 1
            if inline:
                return [], True
            i += 2 if consume_next else 1
            continue
        break
    if i < len(args):
        val = _normalize_word(args[i])
        if val != "-":
            return [args[i]], False
    return [], False


def _python_script_args(args):
    return _parse_python_args(args)[0]


def _parse_shell_args(args):
    i = 0
    stdin_flag = False
    while i < len(args):
        raw = args[i]
        opt = _normalize_word(raw)
        if opt == "--":
            i += 1
            break
        if opt == "-":
            return [], False
        if opt.startswith("-") or opt.startswith("+"):
            if opt.startswith("--"):
                name, eq, _ = opt.partition("=")
                if name == "--command":
                    return [], True
                if name in ("--rcfile", "--init-file"):
                    i += 1 if eq else 2
                    continue
                if name in ("--help", "--version"):
                    return [], True
                i += 1
                continue
            sign = opt[0]
            cluster = opt[1:]
            pos = 0
            consume_next = False
            inline = False
            while pos < len(cluster):
                ch = cluster[pos]
                if sign == "-" and ch == "c":
                    inline = True
                    break
                if sign == "-" and ch == "s":
                    stdin_flag = True
                    pos += 1
                    continue
                if ch in ("o", "O"):
                    if pos + 1 < len(cluster):
                        break
                    consume_next = True
                    break
                pos += 1
            if inline:
                return [], True
            i += 2 if consume_next else 1
            continue
        break
    if stdin_flag:
        return [], False
    if i < len(args):
        val = _normalize_word(args[i])
        if val != "-":
            return [args[i]], False
    return [], False


def _shell_script_args(args):
    return _parse_shell_args(args)[0]


def _parse_rscript_args(args):
    i = 0
    while i < len(args):
        raw = args[i]
        opt = _normalize_word(raw)
        if opt == "--":
            i += 1
            break
        if opt == "-":
            return [], False
        if opt.startswith("-") and opt != "-":
            if opt.startswith("--"):
                name, eq, _ = opt.partition("=")
                if name in ("--expr", "--e"):
                    return [], True
                if name == "--file":
                    if eq:
                        return [raw.split("=", 1)[1]], False
                    if i + 1 < len(args):
                        return [args[i + 1]], False
                    return [], False
                if name in ("--default-packages", "--encoding"):
                    i += 1 if eq else 2
                    continue
                if name in ("--help", "--version"):
                    return [], True
                i += 1
                continue
            cluster = opt[1:]
            if cluster.startswith("e"):
                return [], True
            if cluster.startswith("f"):
                if len(cluster) > 1:
                    return [raw[2:]], False
                if i + 1 < len(args):
                    return [args[i + 1]], False
                return [], False
            i += 1
            continue
        break
    if i < len(args):
        val = _normalize_word(args[i])
        if val != "-":
            return [args[i]], False
    return [], False


def _rscript_script_args(args):
    return _parse_rscript_args(args)[0]


def _parse_perl_args(args):
    i = 0
    while i < len(args):
        raw = args[i]
        opt = _normalize_word(raw)
        if opt == "--":
            i += 1
            break
        if opt == "-":
            return [], False
        if opt.startswith("-") and opt != "-":
            if opt.startswith("--"):
                name = opt.split("=", 1)[0]
                if name in ("--help", "--version"):
                    return [], True
                i += 1
                continue
            cluster = opt[1:]
            pos = 0
            consume_next = False
            inline = False
            while pos < len(cluster):
                ch = cluster[pos]
                if ch in ("e", "E"):
                    inline = True
                    break
                if ch in ("M", "m", "I", "K", "F"):
                    rest = cluster[pos + 1:]
                    if rest:
                        pos = len(cluster)
                        break
                    consume_next = True
                    pos = len(cluster)
                    break
                if ch in ("d", "D", "C", "i", "x", "V"):
                    rest = cluster[pos + 1:]
                    if rest:
                        pos = len(cluster)
                        break
                    pos += 1
                    continue
                if ch == "0":
                    pos += 1
                    while pos < len(cluster) and cluster[pos].isdigit():
                        pos += 1
                    continue
                if ch == "l":
                    pos += 1
                    while pos < len(cluster) and cluster[pos].isdigit():
                        pos += 1
                    continue
                if ch in "acfhnpSsTtuvwWX":
                    pos += 1
                    continue
                pos = len(cluster)
                break
            if inline:
                return [], True
            i += 2 if consume_next else 1
            continue
        break
    if i < len(args):
        val = _normalize_word(args[i])
        if val != "-":
            return [args[i]], False
    return [], False


def _parse_ruby_args(args):
    i = 0
    while i < len(args):
        raw = args[i]
        opt = _normalize_word(raw)
        if opt == "--":
            i += 1
            break
        if opt == "-":
            return [], False
        if opt.startswith("-") and opt != "-":
            if opt.startswith("--"):
                name, eq, _ = opt.partition("=")
                if name in ("--help", "--version", "--copyright"):
                    return [], True
                if name in ("--encoding", "--external-encoding",
                            "--internal-encoding"):
                    i += 1 if eq else 2
                    continue
                i += 1
                continue
            cluster = opt[1:]
            pos = 0
            consume_next = False
            inline = False
            while pos < len(cluster):
                ch = cluster[pos]
                if ch == "e":
                    inline = True
                    break
                if ch in ("I", "r", "C", "E"):
                    rest = cluster[pos + 1:]
                    if rest:
                        pos = len(cluster)
                        break
                    consume_next = True
                    pos = len(cluster)
                    break
                if ch in ("K", "F", "T", "W", "0", "i", "x"):
                    rest = cluster[pos + 1:]
                    if rest:
                        pos = len(cluster)
                        break
                    pos += 1
                    continue
                if ch in "acdlnpsvwSh":
                    pos += 1
                    continue
                pos = len(cluster)
                break
            if inline:
                return [], True
            i += 2 if consume_next else 1
            continue
        break
    if i < len(args):
        val = _normalize_word(args[i])
        if val != "-":
            return [args[i]], False
    return [], False


_NODE_LONG_ARG_OPTS = {
    "--require", "--loader", "--experimental-loader", "--import",
    "--conditions", "--input-type", "--env-file", "--env-file-if-exists",
    "--title", "--inspect-port", "--max-old-space-size", "--v8-pool-size",
    "--diagnostic-dir", "--redirect-warnings", "--disable-warning",
    "--experimental-config-file", "--experimental-default-type",
    "--cpu-prof-dir", "--cpu-prof-name", "--heap-prof-dir",
    "--heap-prof-name", "--snapshot-blob", "--openssl-config",
    "--icu-data-dir", "--tls-cipher-list", "--watch-path",
    "--use-largepages",
}


def _parse_node_args(args):
    i = 0
    while i < len(args):
        raw = args[i]
        opt = _normalize_word(raw)
        if opt == "--":
            i += 1
            break
        if opt == "-":
            return [], False
        if opt.startswith("-") and opt != "-":
            if opt.startswith("--"):
                name, eq, _ = opt.partition("=")
                if name in ("--eval", "--print"):
                    return [], True
                if name in ("--help", "--version"):
                    return [], True
                if name in _NODE_LONG_ARG_OPTS:
                    i += 1 if eq else 2
                    continue
                i += 1
                continue
            cluster = opt[1:]
            pos = 0
            consume_next = False
            inline = False
            while pos < len(cluster):
                ch = cluster[pos]
                if ch in ("e", "p"):
                    inline = True
                    break
                if ch in ("r", "C"):
                    rest = cluster[pos + 1:]
                    if rest:
                        pos = len(cluster)
                        break
                    consume_next = True
                    pos = len(cluster)
                    break
                pos += 1
            if inline:
                return [], True
            i += 2 if consume_next else 1
            continue
        break
    if i < len(args):
        val = _normalize_word(args[i])
        if val != "-":
            return [args[i]], False
    return [], False


def _parse_php_args(args):
    i = 0
    while i < len(args):
        raw = args[i]
        opt = _normalize_word(raw)
        if opt == "--":
            i += 1
            break
        if opt == "-":
            return [], False
        if opt.startswith("-") and opt != "-":
            if opt.startswith("--"):
                name, eq, _ = opt.partition("=")
                if name == "--file":
                    if eq:
                        return [raw.split("=", 1)[1]], False
                    if i + 1 < len(args):
                        return [args[i + 1]], False
                    return [], False
                if name in ("--help", "--version", "--info",
                            "--modules", "--ini"):
                    return [], True
                if name in ("--rf", "--rc", "--re", "--ri", "--rz"):
                    i += 1 if eq else 2
                    continue
                i += 1
                continue
            cluster = opt[1:]
            pos = 0
            consume_next = False
            while pos < len(cluster):
                ch = cluster[pos]
                if ch in ("f", "F"):
                    rest = opt[2 + pos:]
                    if rest:
                        return [rest], False
                    if i + 1 < len(args):
                        return [args[i + 1]], False
                    return [], False
                if ch == "r":
                    return [], True
                if ch in ("B", "R", "E"):
                    return [], True
                if ch in ("d", "c", "z"):
                    rest = cluster[pos + 1:]
                    if rest:
                        break
                    consume_next = True
                    break
                if ch in "lmivhnswaeq":
                    pos += 1
                    continue
                pos = len(cluster)
                break
            i += 2 if consume_next else 1
            continue
        break
    if i < len(args):
        val = _normalize_word(args[i])
        if val != "-":
            return [args[i]], False
    return [], False


def _parse_lua_args(args):
    i = 0
    while i < len(args):
        raw = args[i]
        opt = _normalize_word(raw)
        if opt == "--":
            i += 1
            break
        if opt == "-":
            return [], False
        if opt.startswith("-") and opt != "-":
            if opt.startswith("--"):
                name = opt.split("=", 1)[0]
                if name in ("--help", "--version"):
                    return [], True
                i += 1
                continue
            cluster = opt[1:]
            pos = 0
            consume_next = False
            inline = False
            while pos < len(cluster):
                ch = cluster[pos]
                if ch == "e":
                    inline = True
                    break
                if ch in ("l", "j"):
                    rest = cluster[pos + 1:]
                    if rest:
                        pos = len(cluster)
                        break
                    consume_next = True
                    pos = len(cluster)
                    break
                if ch in "ivEWb":
                    pos += 1
                    continue
                pos = len(cluster)
                break
            if inline:
                return [], True
            i += 2 if consume_next else 1
            continue
        break
    if i < len(args):
        val = _normalize_word(args[i])
        if val != "-":
            return [args[i]], False
    return [], False


_JULIA_LONG_ARG_OPTS = {
    "--procs", "--threads", "--sysimage", "--project", "--startup-file",
    "--compile", "--output-o", "--output-bc", "--output-ji",
    "--output-unopt-bc", "--output-exe", "--output-asm", "--depwarn",
    "--color", "--history-file", "--banner", "--heap-size-hint",
    "--gcthreads", "--min-optlevel", "--optimize", "--check-bounds",
    "--math-mode", "--inline",
}


def _parse_julia_args(args):
    i = 0
    while i < len(args):
        raw = args[i]
        opt = _normalize_word(raw)
        if opt == "--":
            i += 1
            break
        if opt == "-":
            return [], False
        if opt.startswith("-") and opt != "-":
            if opt.startswith("--"):
                name, eq, _ = opt.partition("=")
                if name in ("--eval", "--print"):
                    return [], True
                if name in ("--help", "--version"):
                    return [], True
                if name in _JULIA_LONG_ARG_OPTS:
                    i += 1 if eq else 2
                    continue
                i += 1
                continue
            cluster = opt[1:]
            pos = 0
            consume_next = False
            inline = False
            while pos < len(cluster):
                ch = cluster[pos]
                if ch in ("e", "E"):
                    inline = True
                    break
                if ch in ("p", "t", "J", "O"):
                    rest = cluster[pos + 1:]
                    if rest:
                        pos = len(cluster)
                        break
                    consume_next = True
                    pos = len(cluster)
                    break
                if ch in "iqQ":
                    pos += 1
                    continue
                pos = len(cluster)
                break
            if inline:
                return [], True
            i += 2 if consume_next else 1
            continue
        break
    if i < len(args):
        val = _normalize_word(args[i])
        if val != "-":
            return [args[i]], False
    return [], False


_EVAL_PARSERS = {
    "perl": _parse_perl_args,
    "ruby": _parse_ruby_args,
    "node": _parse_node_args,
    "php": _parse_php_args,
    "lua": _parse_lua_args,
    "julia": _parse_julia_args,
}


def _eval_script_args(name, args):
    low = name.lower()
    if low == "nodejs":
        low = "node"
    if low == "luajit":
        low = "lua"
    parser = _EVAL_PARSERS.get(low)
    if parser is None:
        return []
    return parser(args)[0]


def _parse_awk_args(args):
    files = []
    inline = False
    i = 0
    while i < len(args):
        raw = args[i]
        opt = _normalize_word(raw)
        if opt == "--":
            i += 1
            break
        if opt == "-":
            return files, inline
        if opt.startswith("-") and opt != "-":
            if opt.startswith("--"):
                name, eq, _ = opt.partition("=")
                if name == "--file":
                    if eq:
                        files.append(raw.split("=", 1)[1])
                        i += 1
                        continue
                    if i + 1 < len(args):
                        files.append(args[i + 1])
                        i += 2
                        continue
                    i += 1
                    continue
                if name == "--source":
                    inline = True
                    i += 1 if eq else 2
                    continue
                if name == "--include":
                    if eq:
                        files.append(raw.split("=", 1)[1])
                        i += 1
                        continue
                    if i + 1 < len(args):
                        files.append(args[i + 1])
                        i += 2
                        continue
                    i += 1
                    continue
                if name in ("--load", "--assign", "--field-separator"):
                    i += 1 if eq else 2
                    continue
                if name in ("--help", "--version"):
                    return files, True
                i += 1
                continue
            cluster = opt[1:]
            pos = 0
            consume_next = False
            while pos < len(cluster):
                ch = cluster[pos]
                rest = opt[2 + pos:]
                if ch in ("f", "E", "i"):
                    if rest:
                        files.append(rest)
                        break
                    if i + 1 < len(args):
                        files.append(args[i + 1])
                        consume_next = True
                    break
                if ch == "e":
                    inline = True
                    if rest:
                        break
                    consume_next = True
                    break
                if ch in ("v", "F", "l"):
                    if rest:
                        break
                    consume_next = True
                    break
                if ch in "bcCdDghLmMnOopPrsStVW":
                    pos += 1
                    continue
                pos = len(cluster)
                break
            i += 2 if consume_next else 1
            continue
        break
    if not files:
        inline = True
    return files, inline


def _awk_script_args(args):
    return _parse_awk_args(args)[0]


def _interpreter_kind(command):
    base = command.rsplit("/", 1)[-1]
    if _PYTHON_RE.match(base):
        return "python"
    low = base.lower()
    if low in _SHELL_NAMES:
        return "shell"
    if low == "rscript":
        return "rscript"
    if low in ("nodejs",):
        return "node"
    if low in ("luajit",):
        return "lua"
    if low in _EVAL_INTERPRETERS:
        return low
    if low in _AWK_INTERPRETERS:
        return "awk"
    return None


def _program_args_info(kind, args):
    if kind == "python":
        return _parse_python_args(args)
    if kind == "shell":
        return _parse_shell_args(args)
    if kind == "rscript":
        return _parse_rscript_args(args)
    if kind == "awk":
        return _parse_awk_args(args)
    if kind and kind.startswith("eval:"):
        kind = kind.split(":", 1)[1]
    if kind in _EVAL_PARSERS:
        return _EVAL_PARSERS[kind](args)
    return [], False


def _script_file_args(kind, args):
    return _program_args_info(kind, args)[0]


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


_STRUCTURAL_KEYWORDS = {
    "if", "then", "else", "elif", "fi", "for", "do", "done", "while",
    "until", "case", "esac", "in", "{", "}", "!", "function", "select",
}


def _consume_option_prefix(command, idx, short_args, long_args):
    """Advance idx past wrapper options (values may be attached or next)."""
    while idx < len(command):
        raw = command[idx]
        opt = _normalize_word(raw)
        if opt == "--":
            return idx + 1
        if opt == "-" or not opt.startswith("-"):
            return idx
        if opt.startswith("--"):
            name, eq, _ = opt.partition("=")
            if name in long_args:
                idx += 1 if eq else 2
            else:
                idx += 1
            continue
        cluster = opt[1:]
        consumed = False
        for pos, ch in enumerate(cluster):
            if ch in short_args:
                if pos + 1 < len(cluster):
                    idx += 1
                    consumed = True
                    break
                idx += 2
                consumed = True
                break
        if consumed:
            continue
        idx += 1
    return idx


def _unwrap_env(command):
    idx = 1
    split_parts = []
    short_args = {"u", "C"}
    long_args = {"--unset", "--chdir", "--argv0"}
    while idx < len(command):
        raw = command[idx]
        opt = _normalize_word(raw)
        if opt == "--":
            idx += 1
            break
        if _ASSIGN_RE.match(raw):
            idx += 1
            continue
        if opt in ("-S", "--split-string"):
            if idx + 1 < len(command):
                split_parts.append(command[idx + 1])
                idx += 2
            else:
                idx += 1
            continue
        if opt.startswith("--split-string="):
            split_parts.append(raw.split("=", 1)[1])
            idx += 1
            continue
        if opt.startswith("-S") and not opt.startswith("--") and len(opt) > 2:
            split_parts.append(opt[2:])
            idx += 1
            continue
        if opt.startswith("--"):
            name, eq, _ = opt.partition("=")
            if name in long_args:
                idx += 1 if eq else 2
            else:
                idx += 1
            continue
        if opt.startswith("-") and opt != "-":
            cluster = opt[1:]
            consumed = False
            for pos, ch in enumerate(cluster):
                if ch in short_args:
                    if pos + 1 < len(cluster):
                        idx += 1
                        consumed = True
                        break
                    idx += 2
                    consumed = True
                    break
            if consumed:
                continue
            idx += 1
            continue
        break
    remaining = command[idx:]
    if split_parts:
        words = []
        for sraw in split_parts:
            decoded = _decode_shell_literal(sraw)
            try:
                words.extend(shlex.split(decoded))
            except ValueError:
                words.extend(decoded.split())
        return words + remaining
    return remaining


def _unwrap_timeout_index(command):
    idx = 1
    duration_seen = False
    options_done = False
    while idx < len(command):
        raw = command[idx]
        opt = _normalize_word(raw)
        if not options_done and opt == "--":
            options_done = True
            idx += 1
            continue
        if not options_done and opt.startswith("-") and opt != "-":
            if opt.startswith("--"):
                name, eq, _ = opt.partition("=")
                if name in ("--signal", "--kill-after"):
                    idx += 1 if eq else 2
                else:
                    idx += 1
                continue
            cluster = opt[1:]
            consumed = False
            for pos, ch in enumerate(cluster):
                if ch in ("s", "k"):
                    if pos + 1 < len(cluster):
                        idx += 1
                        consumed = True
                        break
                    idx += 2
                    consumed = True
                    break
            if consumed:
                continue
            idx += 1
            continue
        if not duration_seen:
            duration_seen = True
            idx += 1
            continue
        break
    return idx


def _unwrap_nice_index(command):
    idx = 1
    while idx < len(command):
        raw = command[idx]
        opt = _normalize_word(raw)
        if opt == "--":
            return idx + 1
        if opt.startswith("--"):
            name, eq, _ = opt.partition("=")
            if name == "--adjustment":
                idx += 1 if eq else 2
            else:
                idx += 1
            continue
        if opt.startswith("-") and opt != "-":
            cluster = opt[1:]
            if cluster.startswith("n"):
                rest = cluster[1:]
                idx += 1 if rest else 2
                continue
            if cluster.isdigit():
                idx += 1
                continue
            idx += 1
            continue
        return idx
    return idx


def _unwrap_xargs_index(command):
    idx = 1
    short_args = {"a", "d", "E", "I", "L", "n", "P", "s"}
    long_args = {
        "--arg-file", "--delimiter", "--eof", "--replace", "--max-lines",
        "--max-args", "--max-procs", "--max-chars", "--process-slot-var",
    }
    while idx < len(command):
        raw = command[idx]
        opt = _normalize_word(raw)
        if opt == "--":
            return idx + 1
        if opt == "-" or not opt.startswith("-"):
            return idx
        if opt.startswith("--"):
            name, eq, _ = opt.partition("=")
            if name in long_args:
                idx += 1 if eq else 2
            else:
                idx += 1
            continue
        cluster = opt[1:]
        consumed = False
        for pos, ch in enumerate(cluster):
            if ch in short_args:
                if pos + 1 < len(cluster):
                    idx += 1
                    consumed = True
                    break
                idx += 2
                consumed = True
                break
        if consumed:
            continue
        idx += 1
    return idx


def _strip_command_prefixes(command):
    """Strip shell keywords, assignments, and supported wrapper commands."""
    command = list(command)
    while command:
        raw = command[0]
        norm = _normalize_word(raw)
        base = norm.rsplit("/", 1)[-1]
        if norm in _STRUCTURAL_KEYWORDS:
            command = command[1:]
            continue
        if _ASSIGN_RE.match(raw):
            command = command[1:]
            continue
        if base == "env":
            command = _unwrap_env(command)
            continue
        if base == "timeout":
            idx = _unwrap_timeout_index(command)
            command = command[idx:]
            continue
        if base == "sudo":
            idx = _consume_option_prefix(
                command, 1,
                {"u", "g", "C", "D", "h", "p", "r", "t", "U", "R", "T"},
                {"--user", "--group", "--close-from", "--chdir", "--host",
                 "--prompt", "--role", "--type", "--other-user", "--chroot",
                 "--command-timeout"})
            while idx < len(command) and _ASSIGN_RE.match(command[idx]):
                idx += 1
            command = command[idx:]
            continue
        if base == "nice":
            idx = _unwrap_nice_index(command)
            command = command[idx:]
            continue
        if base == "nohup":
            idx = _consume_option_prefix(command, 1, set(), set())
            command = command[idx:]
            continue
        if base == "stdbuf":
            idx = _consume_option_prefix(
                command, 1, {"i", "o", "e"},
                {"--input", "--output", "--error"})
            command = command[idx:]
            continue
        if base == "ionice":
            idx = _consume_option_prefix(
                command, 1, {"c", "n", "p", "P", "u"},
                {"--class", "--classdata", "--pid", "--pgid", "--uid"})
            command = command[idx:]
            continue
        if base == "exec":
            idx = _consume_option_prefix(command, 1, {"a"}, set())
            command = command[idx:]
            continue
        if base == "command":
            idx = 1
            query = False
            while idx < len(command):
                opt = _normalize_word(command[idx])
                if opt == "--":
                    idx += 1
                    break
                if opt.startswith("-") and opt != "-":
                    if not opt.startswith("--") and (
                            "v" in opt[1:] or "V" in opt[1:]):
                        query = True
                    idx += 1
                    continue
                break
            if query:
                return []
            command = command[idx:]
            continue
        if base == "time":
            idx = _consume_option_prefix(
                command, 1, {"o", "f"},
                {"--output", "--format", "--signal"})
            command = command[idx:]
            continue
        if base == "builtin":
            command = command[1:]
            continue
        if base == "xargs":
            idx = _unwrap_xargs_index(command)
            command = command[idx:]
            continue
        break
    return command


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
    if lit is None:
        lit = _resolve_tracked_literal_script(raw, assignments)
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


_STDIN_INTERPRETERS = {
    "python", "shell", "rscript", "perl", "ruby", "node", "php", "lua",
    "julia",
}


def _analyze_command(command, assignments, placeholders, literal, dynamic,
                     nested=None, stdin_input=False):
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
        script_args, inline = _program_args_info(kind, command[1:])
        for arg in script_args:
            _check_script_arg(arg, assignments, placeholders,
                              literal, dynamic)
        if any(_normalize_word(arg) == "-" for arg in script_args):
            script_name = norm_cmd.rsplit("/", 1)[-1] or kind
            dynamic.add("stdin script input for {}".format(script_name))
        if kind == "shell" and nested is not None:
            code = _shell_c_code(command[1:])
            if code is not None:
                decoded = _decode_shell_literal(code)
                if decoded.strip():
                    nested(decoded)
        if (kind in _STDIN_INTERPRETERS and not inline
                and not script_args and stdin_input):
            script_name = norm_cmd.rsplit("/", 1)[-1] or kind
            dynamic.add("stdin script input for {}".format(script_name))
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

    Interpreter commands (python/python3/bash/sh/Rscript/perl/ruby/node/php/
    lua/julia/awk -f/etc.) use per-interpreter option tables to locate their
    positional script-file arguments and honor inline-code options. The script
    argument must be fully literal (or a literal tracked scripts-directory
    concatenation); any expansion, glob, quote splice, variable prefix +
    extension, or unresolved assignment content is unresolved dynamic.
    Wrapper prefixes (env, timeout, sudo, nice, nohup, stdbuf, ionice, exec,
    command, time, builtin, xargs) are unwrapped with option-argument maps;
    env -S is re-split. Interpreter invocations fed by stdin/heredoc/herestring
    or a pipe with no script argument fail closed. Direct executable script
    command words and recursive shell -c/eval code are checked as well.
    """
    literal = set()
    dynamic = set()

    def set_assignment(scope, word):
        match = _ASSIGN_RE.match(word)
        if not match:
            return
        value = _literal_assignment_value(match.group(2))
        if value is None:
            scope.pop(match.group(1), None)
        else:
            scope[match.group(1)] = value

    def collect_scope(words, scope):
        if not words:
            return
        if all(_ASSIGN_RE.match(word) for word in words):
            for word in words:
                set_assignment(scope, word)
            return
        first = _normalize_word(words[0])
        if first in ("export", "declare", "typeset", "readonly", "local"):
            for word in words[1:]:
                set_assignment(scope, word)

    def scan(text, inherited=None):
        substitutions = []
        masked, placeholders = _mask_substitutions(text, substitutions)
        records = _shell_command_records(masked)
        scope = dict(inherited or {})
        for words, pipe_in, stdin_redir in records:
            collect_scope(words, scope)
            _analyze_command(
                words, scope, placeholders, literal, dynamic,
                nested=lambda inner, base=scope: scan(inner, base),
                stdin_input=(pipe_in or stdin_redir))
        for inner in substitutions:
            scan(inner, scope)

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
        # Fully literal quote-adjacent concatenation resolves. A fully
        # literal tracked scripts-directory assignment also resolves when the
        # remaining concatenation is literal; dynamic suffixes stay dynamic.
        resolved, dynamic = shell_script_refs(
            'python3 scripts/"export_config.py"\n')
        self.assertIn("scripts/export_config.py", resolved)
        self.assertEqual(dynamic, set())
        resolved, dynamic = shell_script_refs(
            'SDIR=scripts\npython3 "$SDIR/ucsc_hub".py\n')
        self.assertEqual(resolved, {"scripts/ucsc_hub.py"})
        self.assertEqual(dynamic, set())
        resolved, dynamic = shell_script_refs(
            'python3 scripts/"export_config.py"\n')
        self.assertIn("scripts/export_config.py", resolved)
        self.assertEqual(dynamic, set())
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
                # dynamic suffix on a tracked scripts-dir variable
                'SDIR=scripts/; python3 "${SDIR}$(basename helper).py"\n',
                'SDIR=scripts/; python3 "${SDIR}$(printf %s helper).py"\n',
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
                "Rscript --file=scripts/${NAME}.R\n",
                "Rscript --file scripts/${NAME}.R\n",
                "perl scripts/${NAME}.pl\n",
                "node scripts/${NAME}.js\n",
                "awk -f scripts/${NAME}.awk\n",
                "python3 -u scripts/${NAME}.py\n",
                "python3 -W ignore scripts/${NAME}.py\n",
                # direct executable command word (variable-carried prefix)
                "P=scripts/helper; $P.py --x\n",
                # nested shell -c code is recursively analyzed
                "bash -c 'python3 scripts/${NAME}.py'\n",
                "bash -c \"python3 scripts/$(basename helper).py\"\n",
                "sh -c 'SDIR=scripts/; python3 ${SDIR}$(basename helper).py'\n",
                "bash -euo pipefail -c 'python3 scripts/$P.py'\n",
                "eval 'python3 scripts/${NAME}.py'\n",
                "eval 'SDIR=scripts/; python3 ${SDIR}$(basename helper).py'\n",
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

    def test_option_tables_wrappers_stdin_and_tracked_literal_round4(self):
        import tempfile
        with tempfile.TemporaryDirectory(prefix="script-link-r4-") as td:
            root = Path(td)
            scripts = root / "scripts"
            scripts.mkdir()
            for name in ("helper.py", "helper.pl", "helper.rb", "helper.php",
                         "helper.awk", "helper.sh", "helper.R", "helper.js",
                         "helper.lua", "helper.jl"):
                (scripts / name).write_text("x\n")

            literal_snippets = (
                # exact per-interpreter option args (must not infer inline e)
                "perl -Mfeature scripts/helper.pl\n",
                "perl -Mopen scripts/helper.pl\n",
                "perl -I/home/user/lib scripts/helper.pl\n",
                "perl -dkey=val scripts/helper.pl\n",
                "ruby -K scripts/helper.rb\n",
                "ruby -F scripts/helper.rb\n",
                "ruby -Ke scripts/helper.rb\n",
                "ruby -Ilib/e scripts/helper.rb\n",
                "ruby -E UTF-8 scripts/helper.rb\n",
                "php -dmemory_limit=1G scripts/helper.php\n",
                "php -fscripts/helper.php\n",
                "php -f scripts/helper.php\n",
                "php --file=scripts/helper.php\n",
                "php --file scripts/helper.php\n",
                "gawk --file=scripts/helper.awk data.tsv\n",
                "gawk --file scripts/helper.awk data.tsv\n",
                "gawk -fscripts/helper.awk data.tsv\n",
                "gawk -f scripts/helper.awk data.tsv\n",
                "gawk --include=scripts/helper.awk '{print}' data\n",
                "gawk --include scripts/helper.awk '{print}' data\n",
                "gawk -i scripts/helper.awk '{print}' data\n",
                "gawk -iscripts/helper.awk '{print}' data\n",
                "bash -e scripts/helper.sh\n",
                "python3 -E scripts/helper.py\n",
                "node -rfoo scripts/helper.js\n",
                "node -Cfoo scripts/helper.js\n",
                "Rscript --vanilla scripts/helper.R\n",
                "Rscript --file=scripts/helper.R\n",
                "Rscript --file scripts/helper.R\n",
                "lua -lmod scripts/helper.lua\n",
                "julia --threads 4 scripts/helper.jl\n",
                "julia -t4 scripts/helper.jl\n",
                # wrappers (including absolute paths and option args)
                "/usr/bin/env python3 scripts/helper.py\n",
                "env -S 'python3 scripts/helper.py'\n",
                "env -S 'python3 scripts/helper.py --arg'\n",
                "timeout -s KILL 60 python3 scripts/helper.py\n",
                "timeout -k 5 -s KILL 60 python3 scripts/helper.py\n",
                "timeout --signal=KILL 60 python3 scripts/helper.py\n",
                "php -d memory_limit=1G scripts/helper.php\n",
                "gawk -f'scripts/helper.awk' data.tsv\n",
                "sudo --user user python3 scripts/helper.py\n",
                "sudo --user=user python3 scripts/helper.py\n",
                "sudo -u user python3 scripts/helper.py\n",
                "sudo -g group python3 scripts/helper.py\n",
                "sudo -C 3 -h host -r role -t type -U user "
                "python3 scripts/helper.py\n",
                "nice -n 10 python3 scripts/helper.py\n",
                "nice -n10 python3 scripts/helper.py\n",
                "stdbuf -o0 python3 scripts/helper.py\n",
                "ionice -c2 -n7 python3 scripts/helper.py\n",
                "command -p python3 scripts/helper.py\n",
                "exec -a x python3 scripts/helper.py\n",
                "xargs -n1 python3 scripts/helper.py\n",
                "nohup python3 scripts/helper.py\n",
                "builtin python3 scripts/helper.py\n",
                "/usr/bin/time -o /tmp/t python3 scripts/helper.py\n",
                "/usr/bin/time -f %e python3 scripts/helper.py\n",
                "/usr/bin/time -o/tmp/t -f%e python3 scripts/helper.py\n",
                "/usr/bin/time --output=/tmp/t --format=%e "
                "python3 scripts/helper.py\n",
                "/usr/bin/time -a -v -p python3 scripts/helper.py\n",
                "/usr/bin/env timeout -s KILL 60 nice -n 10 "
                "sudo --user user python3 scripts/helper.py\n",
            )
            for snippet in literal_snippets:
                resolved, dynamic = shell_script_refs(snippet, scripts)
                self.assertTrue(resolved, (snippet, resolved, dynamic))
                self.assertEqual(dynamic, set(), (snippet, resolved, dynamic))
                errors = script_linking_errors(
                    [{"name": "r", "shell": snippet, "input": []}], scripts)
                self.assertTrue(any(
                    "references undeclared script" in e for e in errors),
                    (snippet, errors))

            dynamic_snippets = (
                "perl -Mfeature scripts/${NAME}.pl\n",
                "perl -Mopen scripts/${NAME}.pl\n",
                "perl -I/home/user/lib scripts/${NAME}.pl\n",
                "perl -dkey=val scripts/${NAME}.pl\n",
                "ruby -K scripts/${NAME}.rb\n",
                "ruby -F scripts/${NAME}.rb\n",
                "ruby -Ke scripts/${NAME}.rb\n",
                "ruby -Ilib/e scripts/${NAME}.rb\n",
                "ruby -E UTF-8 scripts/${NAME}.rb\n",
                "php -dmemory_limit=1G scripts/${NAME}.php\n",
                "php -fscripts/${NAME}.php\n",
                "php -f scripts/${NAME}.php\n",
                "php --file=scripts/${NAME}.php\n",
                "bash -e scripts/${NAME}.sh\n",
                "python3 -E scripts/${NAME}.py\n",
                "node -rfoo scripts/${NAME}.js\n",
                "Rscript --vanilla scripts/${NAME}.R\n",
                "Rscript --file=scripts/${NAME}.R\n",
                "Rscript --file scripts/${NAME}.R\n",
                "lua -lmod scripts/${NAME}.lua\n",
                "julia --threads 4 scripts/${NAME}.jl\n",
                "gawk --file=scripts/${NAME}.awk data.tsv\n",
                "gawk --file scripts/${NAME}.awk data.tsv\n",
                "gawk -fscripts/${NAME}.awk data.tsv\n",
                "gawk --include=scripts/${NAME}.awk '{print}' data\n",
                "gawk --include scripts/${NAME}.awk '{print}' data\n",
                "gawk -i scripts/${NAME}.awk '{print}' data\n",
                "gawk -iscripts/${NAME}.awk '{print}' data\n",
                "/usr/bin/env python3 scripts/${NAME}.py\n",
                "env -S 'python3 scripts/${NAME}.py'\n",
                "timeout -s KILL 60 python3 scripts/${NAME}.py\n",
                "timeout --kill-after=5 60 python3 scripts/${NAME}.py\n",
                "sudo --user user python3 scripts/${NAME}.py\n",
                "sudo -u user python3 scripts/${NAME}.py\n",
                "sudo -g group python3 scripts/${NAME}.py\n",
                "nice -n 10 python3 scripts/${NAME}.py\n",
                "stdbuf -o0 python3 scripts/${NAME}.py\n",
                "ionice -c2 -n7 python3 scripts/${NAME}.py\n",
                "command -p python3 scripts/${NAME}.py\n",
                "exec -a x python3 scripts/${NAME}.py\n",
                "xargs -n1 python3 scripts/${NAME}.py\n",
                "nohup python3 scripts/${NAME}.py\n",
                "builtin python3 scripts/${NAME}.py\n",
                "/usr/bin/time -o /tmp/t python3 scripts/${NAME}.py\n",
                "/usr/bin/time -f %e python3 scripts/${NAME}.py\n",
            )
            for snippet in dynamic_snippets:
                resolved, dynamic = shell_script_refs(snippet, scripts)
                self.assertEqual(resolved, set(),
                                 (snippet, resolved, dynamic))
                self.assertTrue(dynamic, (snippet, resolved, dynamic))
                errors = script_linking_errors(
                    [{"name": "r", "shell": snippet,
                      "input": ["scripts/helper.py"]}], scripts)
                self.assertTrue(any(
                    "unresolved dynamic" in e for e in errors),
                    (snippet, errors))

            stdin_snippets = (
                "bash <<< 'scripts/helper.sh'\n",
                "bash <<'EOF'\nscripts/helper.sh\nEOF\n",
                "bash < scripts/helper.sh\n",
                "echo 'scripts/helper.py' | bash\n",
                "cat scripts/helper.py | python3\n",
                "env python3 <<< 'print(1)'\n",
                "timeout 60 bash <<< 'scripts/helper.sh'\n",
                "bash -s <<< 'scripts/helper.sh'\n",
                "bash <<< 'scripts/${NAME}.sh'\n",
                "echo 'scripts/${NAME}.py' | bash\n",
                "echo x |\n bash\n",
                "bash <<EOF | cat\nhello\nEOF\n",
            )
            for snippet in stdin_snippets:
                resolved, dynamic = shell_script_refs(snippet, scripts)
                self.assertTrue(
                    any("stdin script input" in d for d in dynamic),
                    (snippet, resolved, dynamic))
            # Heredoc bodies are skipped, and commands after the terminator
            # are still parsed.
            resolved, dynamic = shell_script_refs(
                "bash <<'EOF'\nscripts/helper.sh\nEOF\n"
                "python3 scripts/helper.py\n", scripts)
            self.assertIn("scripts/helper.py", resolved)
            self.assertTrue(any("stdin script input for bash" in d
                                for d in dynamic), dynamic)

            safe_snippets = (
                "python3 -c \"print(1)\"\n",
                "python3 -m json.tool\n",
                "python3 -Wignore scripts/helper.py --arg\n",
                "gawk --source='{print}' data\n",
                "bash -c \"echo hi\"\n",
                "echo x | bash -c \"cat\"\n",
                "echo x | python3 -c \"print(1)\"\n",
                "awk '{print}' <<< data\n",
                "echo x | awk '{print}'\n",
                "perl -e \"print 1\"\n",
                "perl -ne \"print\"\n",
                "perl -lane \"print\"\n",
                "perl -Mfeature -e \"print 1\"\n",
                "perl -E \"print 1\"\n",
                "ruby -E UTF-8 -e \"puts 1\"\n",
                "ruby -e \"puts 1\"\n",
                "ruby -Ke -e \"puts 1\"\n",
                "node -e \"console.log(1)\"\n",
                "node -p \"1+1\"\n",
                "node --eval=\"console.log(1)\"\n",
                "node --print=\"1+1\"\n",
                "php -r \"echo 1;\"\n",
                "Rscript -e \"cat(1)\"\n",
                "Rscript --expr \"cat(1)\"\n",
                "php -dmemory_limit=1G -r \"echo 1;\"\n",
                "gawk -F, -v x=1 '{print}' data\n",
                "awk -v x=1 '{print}' data\n",
                "gawk -e '{print}' data\n",
                "gawk -i inplace '{print}' data\n",
                "julia -e \"1+1\"\n",
                "lua -e \"print(1)\"\n",
                "command -v python3\n",
                "bash | cat\n",
                "bash -s arg\n",
                "tool --outdir $OUT --threads $T data/*.bam\n",
                "python3 scripts/helper.py --outdir scripts/$(date).log\n",
                "echo scripts/README.md\n",
                "scripts/README.md\n",
                '"$(basename helper).py"\n',
            )
            for snippet in safe_snippets:
                resolved, dynamic = shell_script_refs(snippet, scripts)
                self.assertEqual(dynamic, set(),
                                 (snippet, resolved, dynamic))

            tracked_literal = (
                'SDIR=scripts; python3 "$SDIR/helper.py"\n',
                'SDIR=scripts; python3 "$SDIR/helper".py\n',
                'SDIR="scripts"; python3 "${SDIR}/helper.py"\n',
                'SDIR="scripts/"; python3 ${SDIR}helper.py\n',
                'SDIR=scripts/; python3 "${SDIR}helper.py"\n',
                'SDIR=scripts/; python3 "${SDIR}helper".py\n',
                'SDIR=scripts; python3 "${SDIR}/helper.py"\n',
                'SDIR=scripts; python3 "$SDIR"/helper.py\n',
                'SDIR=./scripts; python3 "$SDIR/helper.py"\n',
                'SDIR=scripts; "$SDIR/helper".py\n',
            )
            for snippet in tracked_literal:
                resolved, dynamic = shell_script_refs(snippet, scripts)
                self.assertEqual(resolved, {"scripts/helper.py"},
                                 (snippet, resolved, dynamic))
                self.assertEqual(dynamic, set(),
                                 (snippet, resolved, dynamic))
                errors = script_linking_errors(
                    [{"name": "r", "shell": snippet,
                      "input": ["scripts/helper.py"]}], scripts)
                self.assertEqual(errors, [], (snippet, errors))
            errors = script_linking_errors(
                [{"name": "r", "input": [],
                  "shell": 'SDIR=scripts; python3 "$SDIR/helper.py"\n'}],
                scripts)
            self.assertTrue(any("scripts/helper.py" in e for e in errors),
                            errors)

            tracked_dynamic = (
                'SDIR=scripts; python3 "$SDIR/$(basename helper).py"\n',
                'SDIR=scripts/; python3 '
                '"${SDIR}$(basename helper).py"\n',
                'SDIR=scripts; python3 "$SDIR/${NAME}.py"\n',
                'SDIR=scripts; SDIR=$(pwd); python3 "$SDIR/helper.py"\n',
                "P=scripts/helper; python3 $P.py\n",
            )
            for snippet in tracked_dynamic:
                resolved, dynamic = shell_script_refs(snippet, scripts)
                self.assertTrue(dynamic, (snippet, resolved, dynamic))
                errors = script_linking_errors(
                    [{"name": "r", "shell": snippet,
                      "input": ["scripts/helper.py"]}], scripts)
                self.assertTrue(any(
                    "unresolved dynamic" in e for e in errors),
                    (snippet, errors))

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
                "SDIR=scripts/; python3 "
                "\"${SDIR}$(basename helper).py\"\n",
                "P=scripts/helper; python3 $P.py\n",
                "P=scripts/helper; python3 \"$P\".py\n",
                "P=scripts/helper; python3 ${P}.py\n",
                "P=scripts/helper; EXT=py; python3 $P.$EXT\n",
                "D=scripts; N=helper; python3 ${D}/${N}.py\n",
                "P=scripts/helper; $P.py\n",
                "bash -c 'python3 scripts/${NAME}.py'\n",
                "sh -c 'SDIR=scripts/; python3 "
                "${SDIR}$(basename helper).py'\n",
                "eval 'python3 scripts/${NAME}.py'\n",
                "perl -Mfeature scripts/${NAME}.pl\n",
                "ruby -Ke scripts/${NAME}.rb\n",
                "php -dmemory_limit=1G scripts/${NAME}.php\n",
                "php -fscripts/${NAME}.php\n",
                "gawk --file=scripts/${NAME}.awk data.tsv\n",
                "/usr/bin/env python3 scripts/${NAME}.py\n",
                "env -S 'python3 scripts/${NAME}.py'\n",
                "timeout -s KILL 60 python3 scripts/${NAME}.py\n",
                "sudo --user user python3 scripts/${NAME}.py\n",
                "nice -n 10 python3 scripts/${NAME}.py\n",
                "/usr/bin/time -o /tmp/t python3 scripts/${NAME}.py\n",
                "ruby -K scripts/${NAME}.rb\n",
                "ruby -F scripts/${NAME}.rb\n",
                "gawk --include=scripts/${NAME}.awk '{print}' data\n",
                "gawk -i scripts/${NAME}.awk '{print}' data\n",
                "bash <<< 'scripts/${NAME}.sh'\n",
                "echo x | bash\n"):
            _, original_dynamic = shell_script_refs(snippet)
            self.assertTrue(original_dynamic, snippet)
            _, mutant_dynamic = mutant.shell_script_refs(snippet)
            self.assertEqual(mutant_dynamic, set(), snippet)

    def test_mutation_wrapper_and_tracked_literal_edges_detected(self):
        import tempfile
        source = Path(__file__).read_text()
        with tempfile.TemporaryDirectory(prefix="script-link-r4-mut-") as td:
            scripts = Path(td) / "scripts"
            scripts.mkdir()
            (scripts / "helper.py").write_text("print(1)\n")

            wrapper_anchor = "    command = _strip_command_prefixes(command)\n"
            self.assertEqual(source.count(wrapper_anchor), 1)
            wrapper_mutant = _load_module_from_source(
                source.replace(
                    wrapper_anchor,
                    "    command = list(command)  # MUTANT: wrappers disabled\n",
                    1),
                "script_linking_wrapper_mutant")
            wrapper_snippets = (
                "/usr/bin/env python3 scripts/helper.py\n",
                "env -S 'python3 scripts/helper.py'\n",
                "timeout -s KILL 60 python3 scripts/helper.py\n",
                "sudo --user user python3 scripts/helper.py\n",
                "nice -n 10 python3 scripts/helper.py\n",
                "/usr/bin/time -o /tmp/t python3 scripts/helper.py\n",
            )
            for snippet in wrapper_snippets:
                errors = script_linking_errors(
                    [{"name": "r", "shell": snippet, "input": []}], scripts)
                self.assertTrue(errors, (snippet, errors))
                mutant_errors = wrapper_mutant.script_linking_errors(
                    [{"name": "r", "shell": snippet, "input": []}], scripts)
                self.assertEqual(mutant_errors, [], (snippet, mutant_errors))

            tracked_anchor = (
                "        lit = _resolve_tracked_literal_script"
                "(raw, assignments)\n")
            self.assertEqual(source.count(tracked_anchor), 2)
            tracked_mutant = _load_module_from_source(
                source.replace(tracked_anchor, "        lit = None\n"),
                "script_linking_tracked_mutant")
            snippet = 'SDIR=scripts; python3 "$SDIR/helper.py"\n'
            rule = [{"name": "r", "shell": snippet,
                     "input": ["scripts/helper.py"]}]
            self.assertEqual(script_linking_errors(rule, scripts), [])
            mutant_errors = tracked_mutant.script_linking_errors(rule, scripts)
            self.assertTrue(any(
                "unresolved dynamic" in e for e in mutant_errors),
                mutant_errors)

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
