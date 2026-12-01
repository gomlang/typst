#!/usr/bin/env python3
"""Exercise upstream Typst sections through the CLI.

Each section is compiled independently. Typst's test and test-repr helpers
are supplied as source bindings. Positive checks establish that compilation
completes. Negative checks compare diagnostic messages.
"""
import argparse
from collections import defaultdict
import concurrent.futures
import pathlib
import os
import shutil
import tempfile
import re
import subprocess
import sys

HEADER = re.compile(r"^--- ([\w-]+) ([^\n]*?) ---\s*$", re.M)
PRELUDE = '#let conifer = rgb("#9feb52")\n' + "#let test-repr(a,b) = assert.eq(repr(a),repr(b))\n"


NOTE = re.compile(r'^\s*// Error: (?:"[^"\n]+" )?(?:(?:\d+:)?\d+(?:-(?:\d+:)?\d+)? )?(.*)$', re.M)


def sections(path, errors, stage, modifiers):
    source = path.read_text()
    headers = list(HEADER.finditer(source))
    for index, match in enumerate(headers):
        flags = match[2].split()
        end = headers[index + 1].start() if index + 1 < len(headers) else len(source)
        body = source[match.end():end]
        if stage not in flags or not modifiers and stage == "eval" and flags != ["eval"]:
            continue
        features = next((f[9:-1] for f in flags if f.startswith("features(")), "html,bundle,a11y-extras")
        fmt = {"html": "html", "bundle": "bundle", "paged": "pdf", "pdftags": "pdf",
               "pdf": "pdf", "eval": "html" if "html" in features else "pdf"}[stage]
        notes = [m.replace("VERSION", "0.15.1") for m in NOTE.findall(body)]
        if errors and notes:
            yield match[1], body, path, notes, fmt, features
        elif not errors and not re.search(r"^[ \t]*// (?:Error|Warning):", body, re.M):
            yield match[1], body, path, [], fmt, features


def run(case, binary, root, upstream):
    name, body, path, notes, fmt, features = case
    target = root / path.resolve().relative_to(upstream)
    body = body.removeprefix("\n")
    if body.startswith("#!"):
        first, _, rest = body.partition("\n")
        target.write_text(first + "\n" + PRELUDE + rest)
    else:
        target.write_text(PRELUDE + body)
    output = root / (".out-" + name)
    try:
        result = subprocess.run(
            [binary, "compile", "--creation-timestamp", "43200", "--root", root, "-f", fmt, target, output],
            text=True, capture_output=True, cwd=root,
            env={**os.environ, "TYPST_PACKAGE_PATH": str(root / "packages"),
                 "TYPST_TEST_LIBRARY": "1", "TYPST_DIAGNOSTIC_FORMAT": "short", "TYPST_FEATURES": features},
            timeout=10, check=False,
        )
    except subprocess.TimeoutExpired:
        return name, "timeout"
    finally:
        if output.is_dir():
            shutil.rmtree(output)
        else:
            output.unlink(missing_ok=True)
    if notes:
        if not result.returncode:
            return name, "unexpected success"
        messages = []
        for line in result.stderr.rstrip("\n").splitlines():
            match = (re.match(r"^.*?:\d+:\d+: error: (.*)$", line) or
                     re.match(r"^error: .*?:\d+:\d+: (.*)$", line) or
                     re.match(r"^error: (.*)$", line))
            if match:
                messages.append(match[1])
            elif messages and not line.startswith(("hint:", "warning:")) and not re.match(
                    r"^.*?:\d+:\d+: (?:hint|warning): ", line):
                messages[-1] += r"\n" + line
        if sorted(messages) != sorted(notes):
            return name, f"expected {notes!r}, got {messages!r}"
        return name, None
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
    parser.add_argument("--errors", action="store_true",
                        help="compare negative sections by diagnostic message (excluding spans and hints)")
    parser.add_argument("--stage", choices=["eval", "paged", "html", "bundle", "pdf", "pdftags"], default="eval")
    parser.add_argument("--modifiers", action="store_true", help="include eval sections with extra flags")
    args = parser.parse_args()
    files = sorted(f for path in args.files for f in (path.rglob("*.typ") if path.is_dir() else [path]))
    cases = [case for f in files for case in sections(f, args.errors, args.stage, args.modifiers)]
    upstream = args.upstream.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        shutil.copytree(upstream / "tests/suite", root / "tests/suite")
        module = root / "tests/suite/scripting/module.typ"
        module.write_text('#let conifer = rgb("#9feb52")\n' + module.read_text())
        for pkg in (upstream / "tests/packages").iterdir():
            name, version = pkg.name.rsplit("-", 1)
            fixture = root / "tests/packages" / pkg.name
            shutil.copytree(pkg, fixture)
            alias = root / "packages/test" / name / version
            alias.parent.mkdir(parents=True, exist_ok=True)
            alias.symlink_to(fixture, target_is_directory=True)
        if args.assets:
            shutil.copytree(args.assets, root / "assets")
        grouped = defaultdict(list)
        for case in cases:
            grouped[case[2]].append(case)
        binary = args.binary.resolve()

        def run_file(group):
            return [run(case, binary, root, upstream) for case in group]

        with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
            results = [result for batch in pool.map(run_file, grouped.values()) for result in batch]
    failures = [(n, msg) for n, msg in results if msg is not None]
    for name, reason in failures:
        print(f"{name}\t{reason}")
    print(f"Passed {len(results) - len(failures)} of {len(results)} selected {args.stage} sections", file=sys.stderr)
    return bool(failures) or not cases


if __name__ == "__main__":
    sys.exit(main())
