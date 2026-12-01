#!/usr/bin/env python3
"""Exercise positive eval sections of an upstream Typst suite through the CLI.

Each section is compiled independently. Typst's test and test-repr helpers
are supplied as source bindings. Negative tests, layout/target-specific
sections, and warnings need separate diagnostic and rendering comparisons.
"""
import argparse
import concurrent.futures
import pathlib
import os
import shutil
import tempfile
import re
import subprocess
import sys

HEADER = re.compile(r"^--- ([\w-]+) ([^\n]*?) ---\s*$", re.M)
PRELUDE = '#import "/check.typ"\n#let conifer = rgb("#9feb52")\n' + "#let test = assert.eq\n#let test-repr(a,b) = assert.eq(repr(a),repr(b))\n"


def sections(path):
    source = path.read_text()
    headers = list(HEADER.finditer(source))
    for index, match in enumerate(headers):
        flags = match[2].split()
        end = headers[index + 1].start() if index + 1 < len(headers) else len(source)
        body = source[match.end():end]
        if flags == ["eval"] and not re.search(r"^[ \t]*// (?:Error|Warning):", body, re.M):
            yield match[1], body, path


def run(case, binary, root, upstream):
    name, body, path = case
    target = root / path.resolve().relative_to(upstream).parent / (".section-" + name + ".typ")
    target.write_text(PRELUDE + body)
    try:
        result = subprocess.run(
            [binary, "compile", "--creation-timestamp", "43200", "--root", root, "--creation-timestamp", "43200", "-f", "html", target, "-"],
            text=True, capture_output=True, cwd=root,
            env={**os.environ, "TYPST_PACKAGE_PATH": str(root / "packages")},
            timeout=10, check=False,
        )
    except subprocess.TimeoutExpired:
        return name, "timeout"
    if result.returncode:
        return name, result.stderr.strip().splitlines()[0] if result.stderr else str(result.returncode)
    return name, None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=pathlib.Path)
    parser.add_argument("files", nargs="+", type=pathlib.Path)
    parser.add_argument("--upstream", type=pathlib.Path, required=True)
    parser.add_argument("--assets", type=pathlib.Path, help="typst-dev-assets files directory")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    files = sorted(f for path in args.files for f in (path.rglob("*.typ") if path.is_dir() else [path]))
    cases = [case for f in files for case in sections(f)]
    upstream = args.upstream.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        shutil.copytree(upstream / "tests/suite", root / "tests/suite")
        (root / "check.typ").write_text("#let deprecated = none\n#let gated = none\n#let red = rgb(255, 65, 54)\n")
        module = root / "tests/suite/scripting/module.typ"
        module.write_text('#let conifer = rgb("#9feb52")\n' + module.read_text())
        for pkg in (upstream / "tests/packages").iterdir():
            name, version = pkg.name.rsplit("-", 1)
            shutil.copytree(pkg, root / "packages/test" / name / version)
        if args.assets:
            shutil.copytree(args.assets, root / "assets")
        with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
            results = list(pool.map(lambda c: run(c, args.binary.resolve(), root, upstream), cases))
    failures = [(n, msg) for n, msg in results if msg is not None]
    for name, reason in failures:
        print(f"{name}\t{reason}")
    print(f"Passed {len(results) - len(failures)} of {len(results)} selected eval sections", file=sys.stderr)
    return bool(failures) or not cases


if __name__ == "__main__":
    sys.exit(main())
