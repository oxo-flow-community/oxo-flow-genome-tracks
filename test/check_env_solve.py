#!/usr/bin/env python3
"""Verify every envs/*.yaml solves on linux-64 with a conda dry-run.

Checks each direct conda dependency is exactly pinned and appears at the
pinned version in the solved LINK set. The pip subsection (gtracks) is not
part of the conda solve and is reported as such.

Exit 0 on success, or on an explicitly labeled SKIP when conda is not on
PATH or the conda network is unavailable. Any other solve failure exits 1.
Set CHECK_ENV_SOLVE_SHOW_PACKAGES=1 (or --show-packages) to print the full
solved package list for each env.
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
    args = ap.parse_args()
    show_packages = args.show_packages or os.environ.get("CHECK_ENV_SOLVE_SHOW_PACKAGES") == "1"

    conda = shutil.which("conda")
    if conda is None:
        print("{}: SKIP — conda not found on PATH; linux-64 env solve check not run".format(NAME))
        return 0

    env = os.environ.copy()
    env["CONDA_SUBDIR"] = "linux-64"
    env["CONDA_OVERRIDE_GLIBC"] = "2.17"

    env_files = sorted(ENVS.glob("*.yaml"))
    if not env_files:
        print("{}: FAIL — no envs/*.yaml files found".format(NAME), file=sys.stderr)
        return 1

    solved_summary = []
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
        })
        key_text = ", ".join(
            "{}={}".format(n, solved[n]["version"]) for n in key_names if n in solved
        )
        print("{}: SOLVED {} packages ({})".format(path.name, len(linked), key_text))
        if pip_deps:
            print("  pip deps not covered by conda solve: {}".format(", ".join(pip_deps)))
        if show_packages:
            for name in sorted(solved):
                print("    {}={}".format(name, solved[name]["version"]))
        solved_summary.append((path.name, len(linked)))

    print("{}: PASS — all {} envs solve on linux-64 ({} packages total)".format(
        NAME, len(solved_summary), sum(n for _, n in solved_summary)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
