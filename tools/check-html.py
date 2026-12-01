#!/usr/bin/env python3
"""Compare exported HTML bytes against upstream Typst's tests/ref/html/hashes.txt."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

MASK = (1 << 64) - 1
HEADER = re.compile(r"^--- ([\w-]+) [^\n]* ---\s*$", re.M)
SETUP = """#set page(width: 120pt, height: auto, margin: 10pt)
#set text(size: 10pt)
#let test = assert.eq
#let test-repr(a,b) = assert.eq(repr(a),repr(b))
"""


def typst_hash(output):
    """Rust Hash for a string appends 0xff, followed by SipHash-1-3-128."""
    data = output + b'\xff'
    a, b, c, d = (0x736f6d6570736575, 0x646f72616e646f83,
                  0x6c7967656e657261, 0x7465646279746573)

    def rotate(x, n):
        return ((x << n) | (x >> (64 - n))) & MASK

    def round_once():
        nonlocal a, b, c, d
        a = (a + b) & MASK
        b = rotate(b, 13) ^ a
        a = rotate(a, 32)
        c = (c + d) & MASK
        d = rotate(d, 16) ^ c
        a = (a + d) & MASK
        d = rotate(d, 21) ^ a
        c = (c + b) & MASK
        b = rotate(b, 17) ^ c
        c = rotate(c, 32)

    blocks = data + bytes(7 - len(data) % 8) + bytes([len(data) % 256])
    for i in range(0, len(blocks), 8):
        word = int.from_bytes(blocks[i:i + 8], "little")
        d ^= word
        round_once()
        a ^= word
    c ^= 0xee
    for _ in range(3):
        round_once()
    lo = a ^ b ^ c ^ d
    b ^= 0xdd
    for _ in range(3):
        round_once()
    return f"{a ^ b ^ c ^ d:016x}{lo:016x}"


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
        shutil.copytree(upstream / "tests/suite", root / "tests/suite")
        if args.assets:
            shutil.copytree(args.assets, root / "assets")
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
            path.write_text(SETUP + body)
            try:
                proc = subprocess.run([binary, "compile", "--features", "html,bundle", "--root", root, "--pretty", "-f",
                                       "html", path, "-"], cwd=root, capture_output=True, timeout=20)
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
