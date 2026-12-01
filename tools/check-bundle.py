#!/usr/bin/env python3
"""Compare output paths and individual file bytes with upstream bundle manifests."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import subprocess
import tempfile

from snapshot_hash import typst_bytes_hash
from snapshot_world import prepare


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("--assets", type=Path)
    parser.add_argument("--filter", default="")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    upstream, binary = args.upstream.resolve(), args.binary.resolve()
    refs = {p.stem: p for p in (upstream / "tests/ref/bundle").glob("*.txt")
            if re.search(args.filter, p.stem)}
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        env = prepare(root, upstream, args.assets)
        sections = {}
        for path in (root / "tests/suite").rglob("*.typ"):
            source = path.read_text()
            headers = list(re.finditer(r"^--- ([\w-]+) [^\n]* ---\s*$", source, re.M))
            for i, match in enumerate(headers):
                if match[1] in refs:
                    end = headers[i + 1].start() if i + 1 < len(headers) else len(source)
                    sections[match[1]] = (path.parent, source[match.end():end])

        def compare(name):
            wanted = {}
            for line in refs[name].read_text().splitlines():
                digest, path = line.split(" ", 1)
                wanted[path] = digest
            if name not in sections:
                return 0, len(wanted), "section missing"
            parent, body = sections[name]
            src = parent / (".bundle-" + name + ".typ")
            src.write_text(body)
            out = root / ("out-" + name)
            try:
                result = subprocess.run(
                    [binary, "compile", "--features", "html,bundle,a11y-extras", "--root", root,
                     "--pretty", "--ppi", "72", "--creation-timestamp", "43200", "-f", "bundle", src, out],
                    env=env, cwd=root, capture_output=True, timeout=60)
            except subprocess.TimeoutExpired:
                return 0, len(wanted), "timeout"
            if result.returncode:
                reason = result.stderr.decode(errors="replace").splitlines()
                return 0, len(wanted), reason[0] if reason else f"status {result.returncode}"
            files = {p.relative_to(out).as_posix(): p for p in out.rglob("*") if p.is_file()}
            differences = []
            matched = 0
            for path, digest in wanted.items():
                if path not in files:
                    differences.append(f"missing {path}")
                elif typst_bytes_hash(files[path].read_bytes()) != digest:
                    differences.append(f"{path} differs")
                else:
                    matched += 1
            differences.extend(f"extra {p}" for p in sorted(files.keys() - wanted.keys()))
            return matched, len(wanted), ", ".join(differences)

        names = sorted(refs)
        with ThreadPoolExecutor(args.jobs) as pool:
            results = list(pool.map(compare, names))
        for name, (_, _, reason) in zip(names, results):
            if reason:
                print(f"{name}\t{reason}")
        passes = sum(not reason for _, _, reason in results)
        print(f"Matched {passes} of {len(names)} upstream bundles; "
              f"{sum(v[0] for v in results)} of {sum(v[1] for v in results)} member files")
        return passes != len(names) or not names


if __name__ == "__main__":
    raise SystemExit(main())
