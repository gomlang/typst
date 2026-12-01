#!/usr/bin/env python3
"""Compare exported HTML bytes against upstream Typst's tests/ref/html/hashes.txt."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import subprocess
import tempfile

from snapshot_world import prepare

from snapshot_hash import typst_hash

HEADER = re.compile(r"^--- ([\w-]+) [^\n]* ---\s*$", re.M)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("--filter", default="", help="regular expression matching section names")
    parser.add_argument("--assets", type=Path, help="typst-dev-assets files directory")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    binary = args.binary.resolve()
    upstream = args.upstream.resolve()
    refs = {name: digest for digest, name in (line.split() for line in
            (upstream / "tests/ref/html/hashes.txt").read_text().splitlines())
            if re.search(args.filter, name)}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        env = prepare(root, upstream, args.assets)
        cases = {}
        for path in sorted((root / "tests/suite").rglob("*.typ")):
            source = path.read_text()
            headers = list(HEADER.finditer(source))
            for i, match in enumerate(headers):
                name = match[1]
                if name in refs:
                    end = headers[i + 1].start() if i + 1 < len(headers) else len(source)
                    cases[name] = path.parent / (".html-" + name + ".typ"), source[match.end():end]

        def check(name):
            if name not in cases:
                return "section missing"
            path, body = cases[name]
            path.write_text(body)
            try:
                proc = subprocess.run([binary, "compile", "--creation-timestamp", "43200",
                                       "--features", "html,bundle,a11y-extras", "--root", root, "--pretty", "-f",
                                       "html", path, "-"], cwd=root, env=env, capture_output=True, timeout=20)
            except subprocess.TimeoutExpired:
                return "timeout"
            if proc.returncode:
                return proc.stderr.decode(errors="replace").strip().splitlines()[0] if proc.stderr else "failed"
            digest = typst_hash(proc.stdout)
            return "" if refs[name] == digest else f"HTML differs ({digest})"

        with ThreadPoolExecutor(args.jobs) as pool:
            mismatches = [(n, reason) for n, reason in zip(refs, pool.map(check, refs)) if reason]
        for name, reason in mismatches:
            print(f"{name}\t{reason}")
        print(f"Matched {len(refs)-len(mismatches)} of {len(refs)} upstream HTML snapshots")
        return bool(mismatches) or not refs


if __name__ == "__main__":
    raise SystemExit(main())
