#!/usr/bin/env python3
"""Port of the upstream genome_tracks 'config_export' rule run block.

Upstream json.dump()s the loaded Snakemake config dict into
{result_path}/configs/{project_name}_config.yaml. The oxo-flow equivalent of
"the loaded config" is the [config] table of the workflow file.

Usage:
  export_config.py WORKFLOW.oxoflow OUT.yaml

Runs on the system python3 (Python 3.8+ syntax, stdlib only). On Python 3.11+
the stdlib `tomllib` parses the workflow; on older system pythons (for example
Ubuntu 20.04/22.04's 3.8/3.10) an embedded stdlib-only reader parses the
[config] table instead, so the helper rule never needs a conda environment.
"""
import json
import re
import sys

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    tomllib = None


def _strip_comment(line):
    """Drop a TOML # comment outside basic/literal strings."""
    out = []
    quote = None
    escape = False
    for ch in line:
        if escape:
            out.append(ch)
            escape = False
            continue
        if quote == '"' and ch == "\\":
            out.append(ch)
            escape = True
            continue
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
            out.append(ch)
            continue
        if ch == "#":
            break
        out.append(ch)
    return "".join(out).strip()


def _bracket_depth(text):
    """Net [ ] depth of a TOML value, ignoring brackets inside strings."""
    depth = 0
    quote = None
    escape = False
    for ch in text:
        if escape:
            escape = False
            continue
        if quote == '"' and ch == "\\":
            escape = True
            continue
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
    return depth


def _split_top_level(text):
    items = []
    start = 0
    depth = 0
    quote = None
    escape = False
    for idx, ch in enumerate(text):
        if escape:
            escape = False
            continue
        if quote == '"' and ch == "\\":
            escape = True
            continue
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        elif ch == "," and depth == 0:
            items.append(text[start:idx])
            start = idx + 1
    if quote or depth != 0:
        raise ValueError("unbalanced array value")
    tail = text[start:]
    if tail.strip():
        items.append(tail)
    return [item.strip() for item in items if item.strip()]


def _parse_string(text):
    if text[0] == "'":
        end = text.find("'", 1)
        if end == -1 or text[end + 1:].strip():
            raise ValueError("invalid literal string: {!r}".format(text))
        return text[1:end]
    out = []
    i = 1
    escapes = {"b": "\b", "t": "\t", "n": "\n", "f": "\f", "r": "\r",
               '"': '"', "\\": "\\"}
    while i < len(text):
        ch = text[i]
        if ch == '"':
            if text[i + 1:].strip():
                raise ValueError("trailing text after string: {!r}".format(text))
            return "".join(out)
        if ch == "\\":
            i += 1
            if i >= len(text):
                raise ValueError("unterminated escape: {!r}".format(text))
            esc = text[i]
            if esc in escapes:
                out.append(escapes[esc])
            elif esc in ("u", "U"):
                width = 4 if esc == "u" else 8
                digits = text[i + 1:i + 1 + width]
                if (len(digits) != width
                        or not re.fullmatch(r"[0-9A-Fa-f]+", digits)):
                    raise ValueError("bad unicode escape in {!r}".format(text))
                out.append(chr(int(digits, 16)))
                i += width
            else:
                raise ValueError("unsupported escape \\{}".format(esc))
        else:
            out.append(ch)
        i += 1
    raise ValueError("unterminated string: {!r}".format(text))


def _parse_value(text):
    text = text.strip()
    if not text:
        raise ValueError("empty value")
    if text.startswith('"""') or text.startswith("'''"):
        raise ValueError("multiline strings are not supported before Python 3.11")
    if text[0] in ('"', "'"):
        return _parse_string(text)
    if text[0] == "[":
        if not text.endswith("]"):
            raise ValueError("unterminated array: {!r}".format(text))
        return [_parse_value(item) for item in _split_top_level(text[1:-1])]
    if text == "true":
        return True
    if text == "false":
        return False
    compact = text.replace("_", "")
    if re.fullmatch(r"[+-]?(?:0|[1-9][0-9]*)", compact):
        return int(compact)
    if re.fullmatch(r"[+-]?(?:inf|nan)", compact):
        return float(compact)
    if re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", compact) \
            and (any(c in compact for c in ".eE")):
        return float(compact)
    raise ValueError("unsupported TOML value: {!r}".format(text))


def _split_key_value(text):
    quote = None
    escape = False
    for idx, ch in enumerate(text):
        if escape:
            escape = False
            continue
        if quote == '"' and ch == "\\":
            escape = True
            continue
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch == "=":
            return text[:idx].strip(), text[idx + 1:].strip()
    raise ValueError("expected key = value: {!r}".format(text))


def parse_config_fallback(text):
    """Pure-stdlib parser for the workflow [config] table (Python < 3.11)."""
    config = {}
    section = None
    multiline = None
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        lineno = i + 1
        raw = lines[i]
        line = _strip_comment(raw)
        i += 1
        if multiline is not None:
            if multiline in raw:
                multiline = None
            continue
        if not line:
            continue
        if '"""' in line or "'''" in line:
            # Other workflow tables (rule shells) contain triple-quoted
            # strings; skip their bodies so shell lines are never mistaken
            # for table headers. [config] values are flat keys only.
            if section == "config" or (section or "").startswith("config."):
                raise ValueError(
                    "line {}: multiline strings in [config] need Python 3.11+"
                    .format(lineno))
            for delim in ('"""', "'''"):
                if line.count(delim) % 2 == 1:
                    multiline = delim
                    break
            continue
        if line.startswith("["):
            if line.startswith("[["):
                section = None
                continue
            match = re.fullmatch(r"\[\s*([^\[\]]+?)\s*\]", line)
            if not match:
                raise ValueError("line {}: malformed table header {!r}".format(
                    lineno, line))
            name = match.group(1).strip()
            if name == "config" or name.startswith("config."):
                section = name
            else:
                section = None
            continue
        if section is None:
            continue
        key_text, value_text = _split_key_value(line)
        if key_text.startswith(('"', "'")):
            key = _parse_string(key_text)
        elif re.fullmatch(r"[A-Za-z0-9_-]+", key_text):
            key = key_text
        else:
            raise ValueError("line {}: unsupported key {!r}".format(lineno, key_text))
        if not value_text:
            raise ValueError("line {}: empty value for {}".format(lineno, key))
        while _bracket_depth(value_text) > 0 and i < len(lines):
            value_text += " " + _strip_comment(lines[i])
            i += 1
        if _bracket_depth(value_text) != 0:
            raise ValueError("line {}: unterminated array for {}".format(
                lineno, key))
        try:
            value = _parse_value(value_text)
        except ValueError as exc:
            raise ValueError("line {}: {}: {}".format(lineno, key, exc))
        target = config
        if section != "config":
            for part in section.split(".")[1:]:
                target = target.setdefault(part, {})
                if not isinstance(target, dict):
                    raise ValueError("line {}: {} conflicts with a non-table "
                                     "value".format(lineno, section))
        target[key] = value
    return config


def load_config(path):
    if tomllib is not None:
        with open(path, "rb") as fh:
            return tomllib.load(fh).get("config", {})
    with open(path, "r", encoding="utf-8") as fh:
        return parse_config_fallback(fh.read())


def main():
    if len(sys.argv) != 3:
        print("usage: export_config.py WORKFLOW.oxoflow OUT.yaml", file=sys.stderr)
        return 1
    config = load_config(sys.argv[1])
    with open(sys.argv[2], "w") as outfile:
        json.dump(config, outfile)
    return 0


if __name__ == "__main__":
    sys.exit(main())
