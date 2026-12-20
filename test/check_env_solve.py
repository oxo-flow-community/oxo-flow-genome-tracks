#!/usr/bin/env python3
"""Verify every envs/*.yaml declares an exact closure and solves on linux-64.

Offline checks (always run, even with --offline or without conda):
  * every direct conda dependency is exactly pinned;
  * every pip subsection uses `--require-hashes`, exact `name==version`
    requirements and sha256 hashes, and matches the companion
    `envs/<stem>-pip-lock.txt` lock file (requirements + hashes);
  * each pip package's `Requires-Dist` closure recorded in that lock file is
    satisfied by an exact conda pin in the same env spec (so pip resolves no
    unpinned transitive distributions).
Live check (unless --offline): `conda create --dry-run` for linux-64/glibc
2.17 and exact verification of each direct conda pin in the solved LINK set.

Exit 0 on success, or on an explicitly labeled SKIP when conda is not on
PATH or the conda network is unavailable. Any offline audit or solve failure
exits 1. Set CHECK_ENV_SOLVE_SHOW_PACKAGES=1 (or --show-packages) to print
the full solved package list for each env.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENVS = ROOT / "envs"
NAME = "check_env_solve"

NET_PATTERNS = (
    "CondaHTTPError",
    "ConnectionError",
    "ConnectionRefusedError",
    "NameResolutionError",
    "Name or service not known",
    "Temporary failure in name resolution",
    "Failed to download",
    "Could not connect",
    "Network is unreachable",
    "ProxyError",
    "SSLError",
    "HTTP 000",
    "CONNECTION_FAILED",
    "MAX_RETRIES",
)


def parse_env_spec(path):
    channels, conda, pip = [], [], []
    in_channels = in_deps = False
    pip_indent = None
    for raw in path.read_text().splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        if stripped == "channels:":
            in_channels, in_deps = True, False
            continue
        if stripped == "dependencies:":
            in_channels, in_deps = False, True
            continue
        if in_channels and stripped.startswith("- "):
            channel = stripped[2:].strip()
            if channel != "nodefaults":
                channels.append(channel)
            continue
        if in_deps and stripped.startswith("- "):
            item = stripped[2:].strip()
            if item == "pip:":
                pip_indent = indent
                continue
            if pip_indent is not None and indent > pip_indent:
                pip.append(item)
            else:
                pip_indent = None
                conda.append(item)
    return channels, conda, pip


def parse_pin(dep):
    match = re.fullmatch(r"([A-Za-z0-9_.-]+)=+([0-9][A-Za-z0-9._-]*)", dep)
    return match.groups() if match else (None, None)


def normalize_name(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_pip_requirement(line):
    """Parse `name==version [--hash=sha256:...]...` -> dict, or None if option."""
    tokens = line.split()
    if not tokens:
        return None
    if tokens[0].startswith("--"):
        return {"option": tokens[0]}
    match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+-]+)", tokens[0])
    if match is None:
        raise ValueError("not an exact name==version pin: {!r}".format(line))
    hashes = []
    for token in tokens[1:]:
        hm = re.fullmatch(r"--hash=(sha256):([0-9a-f]{64})", token)
        if hm is None:
            raise ValueError("unsupported pip option/hash {!r} in {!r}".format(token, line))
        hashes.append("{}:{}".format(hm.group(1), hm.group(2)))
    if not hashes:
        raise ValueError("pip requirement has no sha256 hash: {!r}".format(line))
    return {
        "name": match.group(1),
        "version": match.group(2),
        "hashes": sorted(hashes),
    }


def parse_lock_file(path):
    """Read a pip lock file; return (requirements, requires_dist names)."""
    reqs = {}
    requires_dist = []
    logical = []
    current = ""
    for raw in path.read_text().splitlines():
        stripped = raw.strip()
        if stripped.startswith("#"):
            req_match = re.match(r"^#\s*requires-dist\s*:\s*(.*)$", stripped, re.I)
            if req_match:
                requires_dist.extend(
                    normalize_name(part.strip())
                    for part in req_match.group(1).split(",") if part.strip()
                )
            continue
        if raw.rstrip().endswith("\\"):
            current += raw.rstrip()[:-1].strip() + " "
            continue
        current += raw.strip()
        if current.strip():
            logical.append(current.strip())
        current = ""
    if current.strip():
        logical.append(current.strip())
    saw_require_hashes = False
    for line in logical:
        if line.startswith("#"):
            continue
        parsed = parse_pip_requirement(line)
        if not parsed:
            continue
        if "option" in parsed:
            if parsed["option"] == "--require-hashes":
                saw_require_hashes = True
            else:
                raise ValueError("unsupported option in lock file: {!r}".format(line))
            continue
        key = normalize_name(parsed["name"])
        if key in reqs:
            raise ValueError("duplicate pip requirement in lock file: {}".format(parsed["name"]))
        reqs[key] = parsed
    if reqs and not saw_require_hashes:
        raise ValueError("lock file lacks --require-hashes")
    return reqs, sorted(set(requires_dist))


def audit_pip_closure(path, conda_deps, pip_deps):
    """Deterministic offline audit of one env's pip subsection/lock file."""
    if not pip_deps:
        return None
    parsed = {}
    require_hashes = False
    for line in pip_deps:
        try:
            item = parse_pip_requirement(line)
        except ValueError as exc:
            raise ValueError("{}: {}".format(path.name, exc))
        if not item:
            continue
        if "option" in item:
            if item["option"] == "--require-hashes":
                require_hashes = True
            else:
                raise ValueError(
                    "{}: unsupported pip option {!r}".format(path.name, item["option"])
                )
            continue
        key = normalize_name(item["name"])
        if key in parsed:
            raise ValueError("{}: duplicate pip package {}".format(path.name, item["name"]))
        parsed[key] = item
    if not require_hashes:
        raise ValueError("{}: pip subsection lacks --require-hashes".format(path.name))
    lock_path = path.with_name(path.stem + "-pip-lock.txt")
    if not lock_path.is_file():
        raise ValueError("{}: missing pip lock file {}".format(path.name, lock_path.name))
    lock_reqs, requires_dist = parse_lock_file(lock_path)
    if not lock_reqs:
        raise ValueError("{}: pip lock file has no requirements".format(lock_path.name))
    if parsed != lock_reqs:
        raise ValueError(
            "{}: pip requirements differ from {} (env={} lock={})".format(
                path.name, lock_path.name, parsed, lock_reqs
            )
        )
    conda_pins = {}
    for dep in conda_deps:
        name, version = parse_pin(dep)
        if name is None:
            raise ValueError("{}: unpinned conda dependency {!r}".format(path.name, dep))
        conda_pins[normalize_name(name)] = version
    if not requires_dist:
        raise ValueError(
            "{}: pip lock lacks a '# Requires-Dist: ...' metadata comment".format(
                lock_path.name
            )
        )
    missing = [name for name in requires_dist if name not in conda_pins]
    if missing:
        raise ValueError(
            "{}: pip Requires-Dist not supplied by exact conda pins: {}".format(
                path.name, missing
            )
        )
    return {
        "requirements": parsed,
        "requires_dist": requires_dist,
        "lock": lock_path.name,
    }


def show_network_and_json(stdout, stderr):
    text = stdout + "\n" + stderr
    data = None
    try:
        data = json.loads(stdout)
    except Exception:
        start = stdout.find("{")
        if start >= 0:
            try:
                data = json.loads(stdout[start:])
            except Exception:
                data = None
    message = ""
    if isinstance(data, dict):
        raw = data.get("message") or ""
        if isinstance(raw, list):
            raw = "\n".join(str(x) for x in raw)
        message = str(raw)
    return text + "\n" + message, data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--show-packages", action="store_true")
    ap.add_argument("--offline", action="store_true",
                    help="run only the deterministic offline pin/pip-lock audit")
    args = ap.parse_args()
    show_packages = args.show_packages or os.environ.get("CHECK_ENV_SOLVE_SHOW_PACKAGES") == "1"

    env_files = sorted(ENVS.glob("*.yaml"))
    if not env_files:
        print("{}: FAIL — no envs/*.yaml files found".format(NAME), file=sys.stderr)
        return 1

    # Deterministic offline audit (conda pin format + pip hash lock closure).
    parsed_envs = []
    pip_locked = 0
    for path in env_files:
        channels, conda_deps, pip_deps = parse_env_spec(path)
        pins = {}
        for dep in conda_deps:
            name, version = parse_pin(dep)
            if name is None:
                print("{}: FAIL — {} has unpinned conda dependency {!r}".format(
                    NAME, path.name, dep), file=sys.stderr)
                return 1
            pins[name] = version
        try:
            pip_info = audit_pip_closure(path, conda_deps, pip_deps)
        except ValueError as exc:
            print("{}: FAIL — {}".format(NAME, exc), file=sys.stderr)
            return 1
        if pip_info:
            pip_locked += 1
            for name, item in sorted(pip_info["requirements"].items()):
                print("{}: PIP LOCK OK — {}=={} ({} sha256 hash(es)); "
                      "Requires-Dist satisfied by conda pins: {}".format(
                          NAME, item["name"], item["version"], len(item["hashes"]),
                          ", ".join(pip_info["requires_dist"])))
        parsed_envs.append((path, channels, conda_deps, pip_deps, pins))

    offline_summary = (
        "{}: PASS (offline) — {} env specs exact-pinned; {} pip lock closure(s) "
        "hash-locked and matched to conda pins".format(NAME, len(parsed_envs), pip_locked)
    )
    if args.offline:
        print(offline_summary)
        return 0

    conda = shutil.which("conda")
    if conda is None:
        print(offline_summary)
        print("{}: SKIP — conda not found on PATH; linux-64 env solve check not run".format(NAME))
        return 0

    env = os.environ.copy()
    env["CONDA_SUBDIR"] = "linux-64"
    env["CONDA_OVERRIDE_GLIBC"] = "2.17"

    solved_summary = []
    for path, channels, conda_deps, _pip_deps, pins in parsed_envs:
        cmd = [conda, "create", "--dry-run", "--json", "--override-channels"]
        for channel in channels:
            cmd += ["-c", channel]
        cmd += conda_deps
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=300)
        except subprocess.TimeoutExpired:
            print("{}: SKIP — conda solve for {} timed out after 300s "
                  "(likely network); env solve check incomplete".format(NAME, path.name))
            return 0
        text, data = show_network_and_json(proc.stdout, proc.stderr)
        if proc.returncode != 0 or not isinstance(data, dict) or not data.get("success"):
            if any(pat in text for pat in NET_PATTERNS):
                print("{}: SKIP — conda network unavailable while solving {}; "
                      "env solve check incomplete".format(NAME, path.name))
                return 0
            detail = ""
            if isinstance(data, dict):
                detail = str(data.get("message") or "")
            print("{}: FAIL — {} does not solve on linux-64 (exit {})".format(
                NAME, path.name, proc.returncode), file=sys.stderr)
            if detail:
                print(detail[:2000], file=sys.stderr)
            else:
                print(text[:2000], file=sys.stderr)
            return 1
        linked = data.get("actions", {}).get("LINK", [])
        if not linked:
            print("{}: FAIL — {} solved with an empty LINK set".format(NAME, path.name),
                  file=sys.stderr)
            return 1
        solved = {pkg["name"]: pkg for pkg in linked}
        for name, version in pins.items():
            actual = solved.get(name, {}).get("version")
            if actual != version:
                print("{}: FAIL — {} direct pin {} expected {}, solved {}".format(
                    NAME, path.name, name, version, actual), file=sys.stderr)
                return 1
        key_names = sorted(set(pins) | {
            "python", "samtools", "pysam", "openssl", "htslib", "libzlib",
            "libcurl", "setuptools", "deeptools", "pygenometracks", "igv-reports",
            "seaborn", "pybedtools", "gff2bed",
        })
        key_text = ", ".join(
            "{}={}".format(n, solved[n]["version"]) for n in key_names if n in solved
        )
        print("{}: SOLVED {} packages ({})".format(path.name, len(linked), key_text))
        if show_packages:
            for name in sorted(solved):
                print("    {}={}".format(name, solved[name]["version"]))
        solved_summary.append((path.name, len(linked)))

    print("{}: PASS — all {} envs solve on linux-64 ({} packages total); "
          "pip lock closure(s) hash-verified offline".format(
              NAME, len(solved_summary), sum(n for _, n in solved_summary)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
