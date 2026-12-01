#!/usr/bin/env python3
"""Compare PDF structure trees with the upstream Typst pdftags snapshots."""
import argparse
import json
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import tempfile

# The HTML and pdftags runners both hash a Rust String.
html = runpy.run_path(str(Path(__file__).with_name("check-html.py")))
section = html["HEADER"]
typst_hash = html["typst_hash"]
prelude = html["SETUP"] + """#let conifer = rgb("#9feb52")
#let forest = rgb("#43a127")
#let eastern = rgb("#239dad")
#let lines(n, ..args) = range(1, n+1).map(i => numbering(args.pos().at(0, default: "A"), i)).join("\\n")
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("--formatter", type=Path, required=True,
                        help="upstream typst-tests executable supporting the pdftags subcommand")
    parser.add_argument("--assets", type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--filter", default="")
    args = parser.parse_args()
    binary, formatter = args.binary.resolve(), args.formatter.resolve()
    upstream = args.upstream.resolve()
    refs = {name: digest for digest, name in
            (line.split() for line in (upstream / "tests/ref/pdftags/hashes.txt").read_text().splitlines())
            if re.search(args.filter, name)}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        shutil.copytree(upstream / "tests/suite", root / "tests/suite")
        if args.assets:
            shutil.copytree(args.assets, root / "assets")
        cases = {}
        for path in (root / "tests/suite").rglob("*.typ"):
            text = path.read_text()
            headers = list(section.finditer(text))
            for i, hdr in enumerate(headers):
                name = hdr[1]
                if name not in refs:
                    continue
                end = headers[i + 1].start() if i + 1 < len(headers) else len(text)
                src = path.with_name(".pdftags-" + name + ".typ")
                # tests/src/run.rs sets the case name as a fallback document title.
                src.write_text(prelude + "#set document(title: " + json.dumps(name) + ")\n"
                               + text[hdr.end():end])
                cases[name] = src

        def check(name):
            if name not in cases:
                return "section missing"
            src = cases[name]
            pdf = src.with_suffix(".pdf")
            try:
                proc = subprocess.run([binary, "compile", "--root", root, "--features", "a11y-extras",
                                       src, pdf], cwd=root, capture_output=True, timeout=30,
                                      env={**os.environ, "SOURCE_DATE_EPOCH": "0"})
                if proc.returncode:
                    return (proc.stderr.decode(errors="replace").strip() or "compiler failed").splitlines()[0]
                tree = subprocess.run([formatter, "pdftags", pdf], capture_output=True, timeout=30)
                if tree.returncode or tree.stderr:
                    return "formatter: " + (tree.stderr.decode(errors="replace").strip() or "formatter failed").splitlines()[0]
                # The upstream pdftags subcommand prints one extra newline.
                digest = typst_hash(tree.stdout.removesuffix(b"\n"))
                return "" if digest == refs[name] else "PDF structure differs (" + digest + ")"
            except subprocess.TimeoutExpired:
                return "timeout"

        with ThreadPoolExecutor(args.jobs) as pool:
            failed = [(name, reason) for name, reason in zip(refs, pool.map(check, refs)) if reason]
        for name, reason in failed:
            print(f"{name}\t{reason}")
        print(f"Matched {len(refs)-len(failed)} of {len(refs)} upstream PDF tag snapshots")
        return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
