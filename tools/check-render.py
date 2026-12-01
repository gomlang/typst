#!/usr/bin/env python3
"""Compare CLI-rendered pages with the upstream PNG fixtures (requires Pillow).

The Rust test runner also draws translucent boxes for link annotations. The
CLI emits the final publication image, so differences on links include that
test-runner overlay.
"""
import argparse
import concurrent.futures
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from PIL import Image, ImageChops

HEADERS = re.compile(r"^--- ([\w-]+) ([^\n]*?) ---\s*$", re.M)
PRELUDE = """#set page(width: 120pt, height: auto, margin: 10pt)
#set text(size: 10pt)
#let conifer = rgb("#9feb52")
#let forest = rgb("#43a127")
#let lines(n, ..args) = range(1, n + 1).map(i => numbering(args.pos().at(0, default: "A"), i)).join("\\n")
#let test = assert.eq
#let test-repr(a,b) = assert.eq(repr(a),repr(b))
"""


def check(case, root, binary, env):
    name, body, reference, folder, tolerance = case
    src = folder / f".render-{name}.typ"
    src.write_text(PRELUDE + body)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        out = Path(tmp)
        try:
            p = subprocess.run([binary, "compile", "--features", "html,bundle", "--root", root, "--ppi", "72",
                                "--creation-timestamp", "43200", src, out / "{p}.png"],
                               cwd=root, capture_output=True, timeout=30, env=env)
        except subprocess.TimeoutExpired:
            return name, "timeout"
        if p.returncode:
            err = p.stderr.decode(errors="replace").strip().splitlines()
            return name, err[0] if err else f"status {p.returncode}"
        paths = sorted(out.glob("*.png"), key=lambda p: int(p.stem))
        if not paths:
            return name, "no pages"
        pages = [Image.open(p).convert("RGBA") for p in paths]
        size = max(p.width for p in pages), sum(p.height for p in pages) + len(pages) - 1
        with Image.open(reference) as ref:
            if ref.size != size:
                return name, f"size {size}, expected {ref.size}"
            merged = Image.new("RGBA", size, "black")
            y = 0
            for page in pages:
                merged.alpha_composite(page, (0, y))
                y += page.height + 1
            diff = ImageChops.difference(merged, ref.convert("RGBA"))
            maximum = max(hi for _, hi in diff.getextrema())
        return name, "" if maximum <= tolerance else f"max channel difference {maximum}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("--assets", type=Path)
    parser.add_argument("--filter", default="")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    refs = {p.stem: p for p in (args.upstream.resolve() / "tests/ref/render").glob("*.png")
            if re.search(args.filter, p.stem)}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        shutil.copytree(args.upstream / "tests/suite", root / "tests/suite")
        if args.assets:
            shutil.copytree(args.assets, root / "assets")
        for pkg in (args.upstream / "tests/packages").iterdir():
            name, version = pkg.name.rsplit("-", 1)
            shutil.copytree(pkg, root / "packages/test" / name / version)
        env = {**os.environ, "TYPST_PACKAGE_PATH": str(root / "packages")}
        env["TYPST_IGNORE_SYSTEM_FONTS"] = "true"
        if args.assets and (args.assets / "fonts").is_dir():
            env["TYPST_FONT_PATHS"] = str((args.assets / "fonts").resolve())
        env.setdefault("TYPST_ASSET_DIR", str(Path(__file__).resolve().parents[1] / "fonts/assets"))
        cases = []
        for path in sorted((root / "tests/suite").rglob("*.typ")):
            src = path.read_text()
            headers = list(HEADERS.finditer(src))
            for i, header in enumerate(headers):
                name = header[1]
                if name not in refs:
                    continue
                body = src[header.end():headers[i + 1].start() if i + 1 < len(headers) else len(src)]
                tolerance = re.search(r"tolerance\((\d+)\)", header[2])
                cases.append((name, body, refs[name], path.parent, int(tolerance[1]) if tolerance else 1))
        with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
            results = list(pool.map(lambda c: check(c, root, args.binary.resolve(), env), cases))
        missing = sorted(refs.keys() - {name for name, _ in results})
        results.extend((name, "section missing") for name in missing)
        failed = [(name, err) for name, err in results if err]
        for name, error in failed:
            print(f"{name}\t{error}")
        print(f"Matched {len(refs)-len(failed)} of {len(refs)} selected render snapshots")
        return bool(failed) or not refs


if __name__ == "__main__":
    raise SystemExit(main())
