#!/usr/bin/env python3
"""Port of the upstream genome_tracks 'config_export' rule run block.

Upstream json.dump()s the loaded Snakemake config dict into
{result_path}/configs/{project_name}_config.yaml. The oxo-flow equivalent of
"the loaded config" is the [config] table of the workflow file.

Usage:
  export_config.py WORKFLOW.oxoflow OUT.yaml
  export_config.py --bulk-samples WORKFLOW.oxoflow

Runs on the system python3 (Python 3.8+ syntax, stdlib only). On Python 3.11+
the stdlib `tomllib` parses the workflow; on older system pythons (for example
Ubuntu 20.04/22.04's 3.8/3.10) an embedded stdlib-only TOML 1.0 reader parses
the workflow document instead, so the helper rule never needs a conda
environment. The embedded reader is differential-tested against tomllib: it
parses the full TOML subset used by workflows (tables, arrays of tables,
quoted/dotted keys, inline tables, basic/literal/multiline strings with
escapes, arrays, numbers with strict TOML underscore/leading-zero rules,
booleans, dates/times) and fails closed with a line/column error on invalid
or unsupported input instead of silently dropping or corrupting values.
"""
import datetime
import json
import re
import string
import sys

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    tomllib = None


class TomlDecodeError(ValueError):
    """Raised when the fallback TOML reader rejects a document."""


_WS = " \t"
_WS_NL = " \t\n"
_BARE_KEY_CHARS = frozenset(string.ascii_letters + string.digits + "-_")
_KEY_INITIAL_CHARS = _BARE_KEY_CHARS | frozenset("\"'")
_HEX_CHARS = frozenset(string.hexdigits)
_ASCII_CTRL = frozenset(chr(i) for i in range(32)) | frozenset(chr(127))
_ILLEGAL_BASIC = _ASCII_CTRL - frozenset("\t")
_ILLEGAL_ML = _ASCII_CTRL - frozenset("\t\n")
_ILLEGAL_COMMENT = _ILLEGAL_BASIC
_ESCAPES = {
    "\\b": "\b",
    "\\t": "\t",
    "\\n": "\n",
    "\\f": "\f",
    "\\r": "\r",
    '\\"': '"',
    "\\\\": "\\",
}

_TIME_RE_STR = (r"([01][0-9]|2[0-3]):([0-5][0-9]):([0-5][0-9])"
                r"(?:\.([0-9]{1,6})[0-9]*)?")
_LOCALTIME_RE = re.compile(_TIME_RE_STR)
_DATETIME_RE = re.compile(
    r"([0-9]{4})-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])"
    r"(?:[Tt ]" + _TIME_RE_STR +
    r"(?:([Zz])|([+-])([01][0-9]|2[0-3]):([0-5][0-9]))?)?")
_NUMBER_RE = re.compile(
    r"""
0
(?:
    x[0-9A-Fa-f](?:_?[0-9A-Fa-f])*
    |
    b[01](?:_?[01])*
    |
    o[0-7](?:_?[0-7])*
)
|
[+-]?(?:0|[1-9](?:_?[0-9])*)
(?P<floatpart>
    (?:\.[0-9](?:_?[0-9])*)?
    (?:[eE][+-]?[0-9](?:_?[0-9])*)?
)
""",
    re.VERBOSE,
)


def _err(src, pos, msg):
    line = src.count("\n", 0, pos) + 1
    if line == 1:
        column = pos + 1
    else:
        column = pos - src.rindex("\n", 0, pos)
    return TomlDecodeError(
        "invalid TOML at line {}, column {}: {}".format(line, column, msg))


def _fmt_key(key):
    return ".".join(repr(part) for part in key)


def _skip(src, pos, chars):
    n = len(src)
    while pos < n and src[pos] in chars:
        pos += 1
    return pos


def _skip_until(src, pos, expect, error_on, error_on_eof):
    idx = src.find(expect, pos)
    if idx == -1:
        idx = len(src)
        if error_on_eof:
            raise _err(src, idx, "expected {!r}".format(expect))
    for j in range(pos, idx):
        if src[j] in error_on:
            raise _err(src, j, "illegal character {!r}".format(src[j]))
    return idx


def _skip_comment(src, pos):
    if pos < len(src) and src[pos] == "#":
        return _skip_until(src, pos + 1, "\n", _ILLEGAL_COMMENT, False)
    return pos


def _skip_comments_and_array_ws(src, pos):
    while True:
        before = pos
        pos = _skip(src, pos, _WS_NL)
        pos = _skip_comment(src, pos)
        if pos == before:
            return pos


class _Flags:
    EXPLICIT_NEST = 1
    FROZEN = 2

    def __init__(self):
        self._tree = {}
        self._pending = set()

    def add_pending(self, key, flag):
        self._pending.add((key, flag))

    def finalize_pending(self):
        for key, flag in self._pending:
            self.set(key, flag, recursive=False)
        self._pending = set()

    def unset_all(self, key):
        tree = self._tree
        for part in key[:-1]:
            if part not in tree:
                return
            tree = tree[part]["nested"]
        tree.pop(key[-1], None)

    def set(self, key, flag, recursive):
        tree = self._tree
        for part in key[:-1]:
            if part not in tree:
                tree[part] = {"flags": set(), "recursive": set(), "nested": {}}
            tree = tree[part]["nested"]
        stem = key[-1]
        if stem not in tree:
            tree[stem] = {"flags": set(), "recursive": set(), "nested": {}}
        node = tree[stem]
        if recursive:
            node["recursive"].add(flag)
        else:
            node["flags"].add(flag)

    def is_(self, key, flag):
        if not key:
            return False
        tree = self._tree
        for part in key[:-1]:
            if part not in tree:
                return False
            node = tree[part]
            if flag in node["recursive"]:
                return True
            tree = node["nested"]
        stem = key[-1]
        if stem not in tree:
            return False
        node = tree[stem]
        return flag in node["flags"] or flag in node["recursive"]


def _get_or_create_nest(data, key, access_lists=True):
    cont = data
    for part in key:
        if part not in cont:
            cont[part] = {}
        cont = cont[part]
        if access_lists and isinstance(cont, list):
            cont = cont[-1]
        if not isinstance(cont, dict):
            raise KeyError(part)
    return cont


def _append_nest_to_list(data, key):
    cont = _get_or_create_nest(data, key[:-1], access_lists=True)
    last = key[-1]
    if last in cont:
        value = cont[last]
        if not isinstance(value, list):
            raise KeyError(last)
        value.append({})
    else:
        cont[last] = [{}]


def _parse_key(src, pos):
    pos, part = _parse_key_part(src, pos)
    key = (part,)
    pos = _skip(src, pos, _WS)
    while pos < len(src) and src[pos] == ".":
        pos += 1
        pos = _skip(src, pos, _WS)
        pos, part = _parse_key_part(src, pos)
        key += (part,)
        pos = _skip(src, pos, _WS)
    return pos, key


def _parse_key_part(src, pos):
    char = src[pos:pos + 1]
    if char and char in _BARE_KEY_CHARS:
        start = pos
        pos = _skip(src, pos, _BARE_KEY_CHARS)
        return pos, src[start:pos]
    if char == "'":
        return _parse_literal_string(src, pos)
    if char == '"':
        return _parse_one_line_basic_string(src, pos)
    raise _err(src, pos, "invalid initial character for a key part")


def _parse_one_line_basic_string(src, pos):
    return _parse_basic_string_inner(src, pos + 1, False)


def _parse_literal_string(src, pos):
    pos += 1
    start = pos
    pos = _skip_until(src, pos, "'", _ILLEGAL_BASIC, True)
    return pos + 1, src[start:pos]


def _parse_basic_string_inner(src, pos, multiline):
    error_on = _ILLEGAL_ML if multiline else _ILLEGAL_BASIC
    pieces = []
    while True:
        if pos >= len(src):
            raise _err(src, pos, "unterminated string")
        char = src[pos]
        if char == '"':
            if not multiline:
                return pos + 1, "".join(pieces)
            if src.startswith('"""', pos):
                return pos + 3, "".join(pieces)
            pieces.append('"')
            pos += 1
            continue
        if char == "\\":
            pos, piece = _parse_escape(src, pos, multiline)
            pieces.append(piece)
            continue
        if char in error_on:
            raise _err(src, pos, "illegal character {!r} in string".format(char))
        pieces.append(char)
        pos += 1


def _parse_escape(src, pos, multiline):
    escape_id = src[pos:pos + 2]
    pos += 2
    if multiline and escape_id in ("\\ ", "\\\t", "\\\n"):
        if escape_id != "\\\n":
            pos = _skip(src, pos, _WS)
            if pos >= len(src):
                return pos, ""
            if src[pos] != "\n":
                raise _err(src, pos, "unescaped '\\' in a string")
            pos += 1
        pos = _skip(src, pos, _WS_NL)
        return pos, ""
    if escape_id == "\\u":
        return _parse_hex_char(src, pos, 4)
    if escape_id == "\\U":
        return _parse_hex_char(src, pos, 8)
    if escape_id in _ESCAPES:
        return pos, _ESCAPES[escape_id]
    raise _err(src, pos, "unescaped '\\' in a string")


def _parse_hex_char(src, pos, width):
    digits = src[pos:pos + width]
    if len(digits) != width or not _HEX_CHARS.issuperset(digits):
        raise _err(src, pos, "invalid hex value")
    pos += width
    value = int(digits, 16)
    if not (0 <= value <= 0xD7FF or 0xE000 <= value <= 0x10FFFF):
        raise _err(src, pos, "escaped character is not a Unicode scalar value")
    return pos, chr(value)


def _parse_multiline_string(src, pos, literal):
    pos += 3
    if src.startswith("\n", pos):
        pos += 1
    if literal:
        start = pos
        end = _skip_until(src, pos, "'''", _ILLEGAL_ML, True)
        result = src[start:end]
        pos = end + 3
    else:
        pos, result = _parse_basic_string_inner(src, pos, True)
    delim = "'" if literal else '"'
    if not src.startswith(delim, pos):
        return pos, result
    pos += 1
    if not src.startswith(delim, pos):
        return pos, result + delim
    pos += 1
    return pos, result + delim * 2


def _parse_array(src, pos):
    pos += 1
    values = []
    pos = _skip_comments_and_array_ws(src, pos)
    if src.startswith("]", pos):
        return pos + 1, values
    while True:
        pos, value = _parse_value(src, pos)
        values.append(value)
        pos = _skip_comments_and_array_ws(src, pos)
        char = src[pos:pos + 1]
        if char == "]":
            return pos + 1, values
        if char != ",":
            raise _err(src, pos, "unclosed array")
        pos += 1
        pos = _skip_comments_and_array_ws(src, pos)
        if src.startswith("]", pos):
            return pos + 1, values


def _parse_inline_table(src, pos):
    pos += 1
    nested = {}
    flags = _Flags()
    pos = _skip(src, pos, _WS)
    if src.startswith("}", pos):
        return pos + 1, nested
    while True:
        pos, key, value = _parse_key_value_pair(src, pos)
        key_parent, key_stem = key[:-1], key[-1]
        if flags.is_(key, _Flags.FROZEN):
            raise _err(src, pos, "cannot mutate immutable namespace {}".format(
                _fmt_key(key)))
        try:
            nest = _get_or_create_nest(nested, key_parent, access_lists=False)
        except KeyError:
            raise _err(src, pos, "cannot overwrite a value")
        if key_stem in nest:
            raise _err(src, pos, "duplicate inline table key {!r}".format(key_stem))
        nest[key_stem] = value
        pos = _skip(src, pos, _WS)
        char = src[pos:pos + 1]
        if char == "}":
            return pos + 1, nested
        if char != ",":
            raise _err(src, pos, "unclosed inline table")
        if isinstance(value, (dict, list)):
            flags.set(key, _Flags.FROZEN, recursive=True)
        pos += 1
        pos = _skip(src, pos, _WS)


def _match_to_datetime(match):
    year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
    hour_str = match.group(4)
    if hour_str is None:
        return datetime.date(year, month, day)
    hour, minute, second = int(hour_str), int(match.group(5)), int(match.group(6))
    frac = match.group(7)
    micros = int(frac.ljust(6, "0")) if frac else 0
    sign = match.group(9)
    tz = None
    if sign:
        delta = datetime.timedelta(hours=int(match.group(10)),
                                   minutes=int(match.group(11)))
        if sign == "-":
            delta = -delta
        tz = datetime.timezone(delta)
    elif match.group(8):
        tz = datetime.timezone.utc
    return datetime.datetime(year, month, day, hour, minute, second, micros,
                             tzinfo=tz)


def _match_to_localtime(match):
    frac = match.group(4)
    micros = int(frac.ljust(6, "0")) if frac else 0
    return datetime.time(int(match.group(1)), int(match.group(2)),
                         int(match.group(3)), micros)


def _parse_value(src, pos):
    char = src[pos:pos + 1]
    if char == '"':
        if src.startswith('"""', pos):
            return _parse_multiline_string(src, pos, False)
        return _parse_one_line_basic_string(src, pos)
    if char == "'":
        if src.startswith("'''", pos):
            return _parse_multiline_string(src, pos, True)
        return _parse_literal_string(src, pos)
    if char == "t" and src.startswith("true", pos):
        return pos + 4, True
    if char == "f" and src.startswith("false", pos):
        return pos + 5, False
    if char == "[":
        return _parse_array(src, pos)
    if char == "{":
        return _parse_inline_table(src, pos)
    match = _DATETIME_RE.match(src, pos)
    if match:
        try:
            value = _match_to_datetime(match)
        except ValueError:
            raise _err(src, pos, "invalid date or datetime")
        return match.end(), value
    match = _LOCALTIME_RE.match(src, pos)
    if match:
        try:
            value = _match_to_localtime(match)
        except ValueError:
            raise _err(src, pos, "invalid local time")
        return match.end(), value
    match = _NUMBER_RE.match(src, pos)
    if match:
        text = match.group()
        if match.group("floatpart"):
            return match.end(), float(text)
        return match.end(), int(text, 0)
    first_three = src[pos:pos + 3]
    if first_three in ("inf", "nan"):
        return pos + 3, float(first_three)
    first_four = src[pos:pos + 4]
    if first_four in ("+inf", "-inf", "+nan", "-nan"):
        return pos + 4, float(first_four)
    raise _err(src, pos, "invalid value")


def _parse_key_value_pair(src, pos):
    pos, key = _parse_key(src, pos)
    if src[pos:pos + 1] != "=":
        raise _err(src, pos, "expected '=' after a key in a key/value pair")
    pos += 1
    pos = _skip(src, pos, _WS)
    pos, value = _parse_value(src, pos)
    return pos, key, value


def _key_value_rule(src, pos, data, flags, header):
    pos, key, value = _parse_key_value_pair(src, pos)
    parent, stem = key[:-1], key[-1]
    abs_parent = header + parent
    for idx in range(1, len(key)):
        cont_key = header + key[:idx]
        if flags.is_(cont_key, _Flags.EXPLICIT_NEST):
            raise _err(src, pos, "cannot redefine namespace {}".format(
                _fmt_key(cont_key)))
        flags.add_pending(cont_key, _Flags.EXPLICIT_NEST)
    if flags.is_(abs_parent, _Flags.FROZEN):
        raise _err(src, pos, "cannot mutate immutable namespace {}".format(
            _fmt_key(abs_parent)))
    try:
        nest = _get_or_create_nest(data, abs_parent)
    except KeyError:
        raise _err(src, pos, "cannot overwrite a value")
    if stem in nest:
        raise _err(src, pos, "cannot overwrite a value")
    if isinstance(value, (dict, list)):
        flags.set(header + key, _Flags.FROZEN, recursive=True)
    nest[stem] = value
    return pos


def _create_dict_rule(src, pos, data, flags):
    pos += 1
    pos = _skip(src, pos, _WS)
    pos, key = _parse_key(src, pos)
    if (flags.is_(key, _Flags.EXPLICIT_NEST)
            or flags.is_(key, _Flags.FROZEN)):
        raise _err(src, pos, "cannot declare {} twice".format(_fmt_key(key)))
    flags.set(key, _Flags.EXPLICIT_NEST, recursive=False)
    try:
        _get_or_create_nest(data, key)
    except KeyError:
        raise _err(src, pos, "cannot overwrite a value")
    if not src.startswith("]", pos):
        raise _err(src, pos, "expected ']' at the end of a table declaration")
    return pos + 1, key


def _create_list_rule(src, pos, data, flags):
    pos += 2
    pos = _skip(src, pos, _WS)
    pos, key = _parse_key(src, pos)
    if flags.is_(key, _Flags.FROZEN):
        raise _err(src, pos, "cannot mutate immutable namespace {}".format(
            _fmt_key(key)))
    flags.unset_all(key)
    flags.set(key, _Flags.EXPLICIT_NEST, recursive=False)
    try:
        _append_nest_to_list(data, key)
    except KeyError:
        raise _err(src, pos, "cannot overwrite a value")
    if not src.startswith("]]", pos):
        raise _err(src, pos,
                   "expected ']]' at the end of an array-of-tables declaration")
    return pos + 2, key


def parse_toml_fallback(text):
    """Parse a TOML document with stdlib only (Python 3.8+)."""
    src = text.replace("\r\n", "\n")
    pos = 0
    data = {}
    flags = _Flags()
    header = ()
    while True:
        pos = _skip(src, pos, _WS)
        if pos >= len(src):
            break
        char = src[pos]
        if char == "\n":
            pos += 1
            continue
        if char in _KEY_INITIAL_CHARS:
            pos = _key_value_rule(src, pos, data, flags, header)
            pos = _skip(src, pos, _WS)
        elif char == "[":
            flags.finalize_pending()
            if src.startswith("[[", pos):
                pos, header = _create_list_rule(src, pos, data, flags)
            else:
                pos, header = _create_dict_rule(src, pos, data, flags)
            pos = _skip(src, pos, _WS)
        elif char != "#":
            raise _err(src, pos, "invalid statement")
        pos = _skip_comment(src, pos)
        if pos >= len(src):
            break
        if src[pos] != "\n":
            raise _err(
                src, pos,
                "expected newline or end of document after a statement")
        pos += 1
    return data


def parse_config_fallback(text):
    """Return the [config] table parsed by the embedded stdlib reader."""
    return parse_toml_fallback(text).get("config", {})


def _load_document(path):
    if tomllib is not None:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    # newline="" preserves lone CR so the fallback parser rejects it exactly
    # like tomllib (universal newlines would silently turn CR into LF).
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return parse_toml_fallback(fh.read())


def _workflow_sample_sources_full(document):
    """Return (sorted bulk, sorted pairs, declared bulk, declared pairs).

    Used by the collision guards to compare against the workflow's declared
    bulk/pair sources instead of trusting a set-equality shortcut on the
    engine-derived samples_list. Fails closed on non-enumerable discovery
    sources, duplicate/ambiguous identifiers, and any [[pairs]] pair_id that
    collides with a bulk sample name. Declaration order is retained for
    baseline-order validation (e.g. --samples ready).
    """
    workflow = document.get("workflow", {})
    if not isinstance(workflow, dict):
        raise ValueError("invalid workflow: [workflow] must be a table")
    tables = [("workflow", workflow)]
    config_table = document.get("config", {})
    if isinstance(config_table, dict):
        tables.append(("config", config_table))
    for table_name, table in tables:
        for key in ("sample_groups_file", "sample_pattern", "pairs_file",
                    "pairs_pattern"):
            value = table.get(key)
            if value not in (None, ""):
                raise ValueError(
                    "collision guard cannot enumerate bulk samples/pairs from "
                    "{}.{}; declare them inline in [[sample_groups]]/[[pairs]]"
                    .format(table_name, key))
    groups = document.get("sample_groups", [])
    if not isinstance(groups, list) or not groups:
        raise ValueError(
            "workflow declares no [[sample_groups]] entries; collision guard "
            "cannot enumerate bulk sample names")
    group_names = set()
    seen = {}
    samples = []
    samples_declared = []
    for idx, group in enumerate(groups):
        if not isinstance(group, dict):
            raise ValueError(
                "[[sample_groups]] entry {} must be a table".format(idx))
        name = group.get("name")
        if not isinstance(name, str) or not name:
            raise ValueError(
                "[[sample_groups]] entry {} needs a non-empty name".format(idx))
        if name in group_names:
            raise ValueError(
                "duplicate [[sample_groups]] name {!r}; duplicate identifiers "
                "create ambiguous bulk fan-out".format(name))
        group_names.add(name)
        members = group.get("samples")
        if not isinstance(members, list):
            raise ValueError(
                "[[sample_groups]] entry {!r} needs a samples array".format(
                    name))
        for sample in members:
            if not isinstance(sample, str) or not sample:
                raise ValueError(
                    "[[sample_groups]] entry {!r} has an empty/non-string "
                    "sample id".format(name))
            if any(ch in sample for ch in (",", "\n", "\r")):
                raise ValueError(
                    "bulk sample id {!r} contains a comma/newline and cannot "
                    "be guarded unambiguously".format(sample))
            if sample in seen:
                raise ValueError(
                    "duplicate bulk sample id {!r} in [[sample_groups]] "
                    "entries {!r} and {!r}".format(
                        sample, seen[sample], name))
            seen[sample] = name
            samples.append(sample)
            samples_declared.append(sample)
    pairs = document.get("pairs", [])
    if not isinstance(pairs, list):
        raise ValueError("[[pairs]] must be an array of tables")
    pair_ids = set()
    pair_ids_declared = []
    for idx, pair in enumerate(pairs):
        if not isinstance(pair, dict):
            raise ValueError("[[pairs]] entry {} must be a table".format(idx))
        pair_id = pair.get("pair_id")
        if not isinstance(pair_id, str) or not pair_id:
            raise ValueError(
                "[[pairs]] entry {} needs a non-empty pair_id".format(idx))
        if any(ch in pair_id for ch in (",", "\n", "\r")):
            raise ValueError(
                "pair_id {!r} contains a comma/newline and cannot be guarded "
                "unambiguously".format(pair_id))
        if pair_id in pair_ids:
            raise ValueError(
                "duplicate [[pairs]] pair_id {!r}; duplicate identifiers "
                "create ambiguity".format(pair_id))
        pair_ids.add(pair_id)
        pair_ids_declared.append(pair_id)
        if pair_id in seen:
            raise ValueError(
                "pair_id {!r} collides with a bulk sample name from "
                "[[sample_groups]] entry {!r}; keep pair IDs disjoint from "
                "bulk samples".format(pair_id, seen[pair_id]))
    return (sorted(samples), sorted(pair_ids),
            samples_declared, pair_ids_declared)


def _workflow_sample_sources(document):
    """Return (sorted bulk sample names, sorted pair IDs)."""
    result = _workflow_sample_sources_full(document)
    return result[0], result[1]


def workflow_bulk_samples(document):
    """Return explicit bulk sample names from [[sample_groups]]."""
    return _workflow_sample_sources(document)[0]


def _split_runtime_list(value, label):
    if value is None or value == "":
        return []
    parts = value.split(",")
    if any(part == "" for part in parts):
        raise ValueError(
            "malformed runtime {} {!r} (empty entry)".format(label, value))
    return parts


def resolve_runtime_bulk_samples(document, runtime_samples_list,
                                 runtime_pairs_list):
    """Reconcile engine-rendered runtime sample/pair lists with declarations.

    The engine's runtime samples_list can be changed by --samples sheets and
    filters (+@sheet, @sheet, explicit names, first:N, ready, matching the
    sheet/sample-selection semantics). The declared workflow tables stay the
    source for pair IDs and for baseline validation; the rendered runtime
    lists are authoritative for the selected bulk samples:
      - baseline (runtime samples_list is exactly the declared bulk+pair union
        in the engine canonical order -- lexicographically sorted by default,
        or declaration order for ready/explicit full filters -- and pairs_list
        matches the declared pairs) -> declared bulk;
      - any other overlap between samples_list and declared/runtime pair IDs is
        ambiguous and fails closed. This check runs independently of set
        equality: a runtime +@sheet that adds all declared pair IDs as extra
        bulk samples can render the same *set* -- or even the same canonical
        declaration order -- as the baseline union. Order alone cannot
        distinguish every runtime sheet from ready at this helper boundary;
        the workflow shell also depends on validate_bulk_samples, which
        rejects pair-ID bulk samples by name for every selected bulk sample
        before guarded rules run;
      - otherwise the runtime samples_list is the authoritative bulk sample
        list.
    """
    (bulk_static, pairs_static, bulk_declared,
     pairs_declared) = _workflow_sample_sources_full(document)
    samples = _split_runtime_list(runtime_samples_list, "samples_list")
    pairs = _split_runtime_list(runtime_pairs_list, "pairs_list")
    if len(set(samples)) != len(samples):
        raise ValueError(
            "duplicate identifiers in runtime samples_list {!r}".format(
                runtime_samples_list))
    if len(set(pairs)) != len(pairs):
        raise ValueError(
            "duplicate identifiers in runtime pairs_list {!r}".format(
                runtime_pairs_list))
    undeclared_pairs = sorted(set(pairs) - set(pairs_static))
    if undeclared_pairs:
        raise ValueError(
            "runtime pairs_list contains undeclared pair_id(s) {}; refusing "
            "collision guard".format(", ".join(undeclared_pairs)))
    static_union = set(bulk_static) | set(pairs_static)
    canonical_baselines = {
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
        raise ValueError(
            "runtime samples_list/pairs_list overlap at {}; cannot distinguish "
            "bulk samples from pair IDs; keep runtime sample IDs disjoint from "
            "pair IDs".format(", ".join(repr(x) for x in overlap)))
    return sorted(samples)


def workflow_sc_group_names(document):
    """Return emitted/declared single-cell track group names.

    Reads all [[values]] entries named sc_group (the engine expands sc rules
    over these) plus config.sc_groups (track-consumer groups), validates the
    workflow's static declarations, and fails closed on duplicate/malformed
    sc-group identifiers or any sc_group matching a declared [[pairs]] pair_id
    (pair IDs are plot targets and cannot be single-cell track groups). Used
    by the bulk/validation collision guards.
    """
    _, pair_ids = _workflow_sample_sources(document)
    values = document.get("values", [])
    if not isinstance(values, list):
        raise ValueError("[[values]] must be an array of tables")
    names = []
    seen = {}
    for idx, entry in enumerate(values):
        if not isinstance(entry, dict):
            raise ValueError("[[values]] entry {} must be a table".format(idx))
        name = entry.get("name")
        if not isinstance(name, str) or not name:
            raise ValueError(
                "[[values]] entry {} needs a non-empty name".format(idx))
        items = entry.get("values")
        if not isinstance(items, list):
            raise ValueError(
                "[[values]] entry {!r} needs a values array".format(name))
        if name != "sc_group":
            continue
        for value in items:
            if not isinstance(value, str) or not value:
                raise ValueError(
                    "[[values]] sc_group has an empty/non-string id")
            if any(ch in value for ch in (",", "\n", "\r")):
                raise ValueError(
                    "sc_group id {!r} contains a comma/newline and cannot be "
                    "guarded unambiguously".format(value))
            if value in seen:
                raise ValueError(
                    "duplicate sc_group id {!r} in [[values]]".format(value))
            seen[value] = "values"
            names.append(value)
    config_table = document.get("config", {})
    if isinstance(config_table, dict):
        raw = config_table.get("sc_groups", "")
        if raw not in (None, ""):
            if not isinstance(raw, str):
                raise ValueError("config.sc_groups must be a comma string")
            parts = raw.split(",")
            if any(part == "" for part in parts):
                raise ValueError(
                    "malformed config.sc_groups {!r} (empty entry)".format(raw))
            config_seen = set()
            for part in parts:
                if any(ch in part for ch in ("\n", "\r")):
                    raise ValueError(
                        "sc_group id {!r} contains a newline".format(part))
                if part in config_seen:
                    raise ValueError(
                        "duplicate sc_group id {!r} in config.sc_groups".format(
                            part))
                config_seen.add(part)
                if part not in seen:
                    seen[part] = "config"
                    names.append(part)
    for sc_group in names:
        if sc_group in pair_ids:
            raise ValueError(
                "sc_group id {!r} collides with a [[pairs]] pair_id; pair IDs "
                "are plot targets and cannot be single-cell groups".format(
                    sc_group))
    return sorted(names)


def load_config(path):
    return _load_document(path).get("config", {})


def main():
    args = sys.argv[1:]
    if len(args) == 2 and args[0] == "--bulk-samples":
        try:
            samples = workflow_bulk_samples(_load_document(args[1]))
        except (ValueError, OSError) as exc:
            print("export_config.py: {}".format(exc), file=sys.stderr)
            return 1
        print(",".join(samples))
        return 0
    if len(args) == 2 and args[0] == "--sc-group-names":
        try:
            groups = workflow_sc_group_names(_load_document(args[1]))
        except (ValueError, OSError) as exc:
            print("export_config.py: {}".format(exc), file=sys.stderr)
            return 1
        print(",".join(groups))
        return 0
    if len(args) == 4 and args[0] == "--runtime-bulk-samples":
        try:
            samples = resolve_runtime_bulk_samples(
                _load_document(args[1]), args[2], args[3])
        except (ValueError, OSError) as exc:
            print("export_config.py: {}".format(exc), file=sys.stderr)
            return 1
        print(",".join(samples))
        return 0
    if len(args) != 2:
        print("usage: export_config.py WORKFLOW.oxoflow OUT.yaml\n"
              "       export_config.py --bulk-samples WORKFLOW.oxoflow\n"
              "       export_config.py --runtime-bulk-samples WORKFLOW.oxoflow"
              " SAMPLES_LIST PAIRS_LIST\n"
              "       export_config.py --sc-group-names WORKFLOW.oxoflow",
              file=sys.stderr)
        return 1
    try:
        config = load_config(args[0])
    except (ValueError, OSError) as exc:
        print("export_config.py: {}".format(exc), file=sys.stderr)
        return 1
    with open(args[1], "w") as outfile:
        json.dump(config, outfile)
    return 0


if __name__ == "__main__":
    sys.exit(main())
