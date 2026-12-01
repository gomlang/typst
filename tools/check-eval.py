#!/usr/bin/env python3
"""Exercise upstream Typst sections through the CLI.

Each section is compiled independently with the test library enabled. Positive checks establish that compilation
completes. Negative checks compare diagnostic messages.
"""
import argparse
from collections import Counter, defaultdict
import concurrent.futures
import pathlib
import os
import shutil
import tempfile
import re
import subprocess
import sys

HEADER = re.compile(r"^--- ([\w-]+) ([^\n]*?) ---\s*$", re.M)
NOTE = re.compile(r'^\s*// Error: (?:"[^"\n]+" )?(?:(?:\d+:)?\d+(?:-(?:\d+:)?\d+)? )?(.*)$', re.M)


ANNOTATION = re.compile(
    r'^ *// (Error|Warning|Hint|Trace): (?:\"([^\"]+)\" )?'
    r'(?:(\d+(?::\d+)?(?:-\d+(?::\d+)?)?) )?(?:\((\d+)\) )?(.*)$'
)


def parse_annotations(body, root, target, mode):
    lines, notes = [], []
    for line in body.splitlines(keepends=True):
        note = ANNOTATION.match(line)
        if note:
            notes.append((len(lines), note.groups()))
        else:
            lines.append(line)
    wanted = []
    for offset, (kind, external, bounds, rank, message) in notes:
        if mode == "external" and not external:
            continue
        file = root / external.lstrip("/") if external else target
        source = file.read_text().splitlines(keepends=True) if external else lines

        def byte_at(pos):
            row, colon, column = pos.rpartition(":")
            row = (int(row) if colon else 1) - 1 + (0 if external else offset)
            return len(("".join(source[:row]) + ("".join(source[row:row+1]))[:int(column)-1]).encode())

        lo, _, hi = (bounds or "").partition("-")
        severity = "help" if kind == "Trace" else kind.lower()
        wanted.append((str(file.resolve()) if lo else "", byte_at(lo) if lo else -1, byte_at(hi or lo) if lo else -1, severity, message.replace("VERSION", "0.15.1"), int(rank or 0)))
    return "".join(lines), wanted


def check_annotations(stderr, root, wanted, mode):
    actual = []
    rank = 0
    for line in stderr.splitlines():
        match = re.match(r"^(.*?):\d+:\d+: (error|help|hint|warning): \[(\d+)\.\.(\d+)\] (.*)$", line)
        if match:
            path, kind, start, end, msg = match.groups()
            location = str((root / path).resolve()), int(start), int(end)
        else:
            detached = re.match(r"^(error|help|hint|warning): (.*)$", line)
            if not detached:
                if actual:
                    p, lo, hi, kind, msg, r = actual.pop()
                    actual.append((p, lo, hi, kind, msg + r"\n" + line, r))
                continue
            kind, msg = detached.groups()
            location = "", -1, -1
        if kind in {"error", "warning"}:
            rank = 0
        if kind == "help":
            rank += 1
        actual.append((*location, kind, msg, rank if kind == "help" else 0))
    if mode == "external":
        actual = [item for item in actual if item[3] == "error"]
    elif mode == "all" and not any(item[3] == "help" for item in wanted):
        # Upstream records stack frames only in sections marked trace.
        actual = [item for item in actual if item[3] != "help"]
    expected, emitted = Counter(wanted), Counter(actual)
    if expected != emitted:
        return f"missing {list((expected-emitted).elements())!r}, extra {list((emitted-expected).elements())!r}"
    return None


def sections(path, errors, stage, modifiers, annotations=None):
    source = path.read_text()
    headers = list(HEADER.finditer(source))
    for index, match in enumerate(headers):
        flags = match[2].split()
        end = headers[index + 1].start() if index + 1 < len(headers) else len(source)
        body = source[match.end():end]
        if annotations in {"trace", "external"}:
            if annotations == "trace" and "trace" not in flags:
                continue
            if annotations == "external" and not re.search(r'^\s*// Error: "', body, re.M):
                continue
            stage = next((s for s in flags if s in {"eval","paged","html","bundle","pdf","pdftags"}), "paged")
        elif stage not in flags or not modifiers and stage == "eval" and flags != ["eval"]:
            continue
        features = next((f[9:-1] for f in flags if f.startswith("features(")), "html,bundle,a11y-extras")
        fmt = {"html": "html", "bundle": "bundle", "paged": "svg", "pdftags": "pdf",
               "pdf": "pdf", "eval": "html" if "html" in features else "pdf"}[stage]
        notes = [m.replace("VERSION", "0.15.1") for m in NOTE.findall(body)]
        if annotations == "all":
            if not re.search(r"^[ \t]*// (?:Error|Warning):", body, re.M):
                continue
            yield match[1], body, path, notes, fmt, features, stage
        elif (errors or annotations) and notes:
            yield match[1], body, path, notes, fmt, features, stage
        elif not errors and not re.search(r"^[ \t]*// (?:Error|Warning):", body, re.M):
            yield match[1], body, path, [], fmt, features, stage


def run(case, binary, root, upstream, annotations=None):
    name, body, path, notes, fmt, features, stage = case
    target = root / path.resolve().relative_to(upstream)
    body = body.removeprefix("\n")
    wanted = None
    if annotations:
        body, wanted = parse_annotations(body, root, target, annotations)
    # The Rust fixture runner supplies an otherwise missing document title before PDF export.
    if stage in {"pdf", "pdftags"}:
        prefix = f'#set document(title: "{name}")\n'
        if wanted is not None:
            shift = len(prefix.encode())
            wanted = [(p, lo + shift, hi + shift, kind, msg, rank) if p == str(target.resolve())
                      else (p, lo, hi, kind, msg, rank) for p, lo, hi, kind, msg, rank in wanted]
        body = prefix + body
    target.write_text(body)
    output = root / (".out-" + name)
    destination = output
    if fmt == "svg":
        output.mkdir(exist_ok=True)
        destination = output / "{p}.svg"
    font_paths = root / "assets/fonts"
    font_env = {"TYPST_IGNORE_SYSTEM_FONTS": "true"}
    if font_paths.is_dir():
        font_env["TYPST_FONT_PATHS"] = str(font_paths)
    try:
        result = subprocess.run(
            [binary, "compile", "--creation-timestamp", "43200", "--root", root, "-f", fmt, target, destination],
            text=True, capture_output=True, cwd=root,
            env={"TYPST_ASSET_DIR": str(pathlib.Path(__file__).resolve().parents[1] / "fonts/assets"),
                 **os.environ, **font_env, "TYPST_PACKAGE_PATH": str(root / "packages"),
                 "TYPST_TEST_RANGES": "1" if annotations else "0", "TYPST_TEST_LIBRARY": "1", "TYPST_DIAGNOSTIC_FORMAT": "short", "TYPST_FEATURES": features},
            timeout=10, check=False,
        )
    except subprocess.TimeoutExpired:
        return name, "timeout"
    finally:
        if output.is_dir():
            shutil.rmtree(output)
        else:
            output.unlink(missing_ok=True)
    if wanted is not None:
        if bool(result.returncode) != any(item[3] == "error" for item in wanted):
            return name, f"unexpected exit status {result.returncode}: {result.stderr.strip()}"
        return name, check_annotations(result.stderr, root, wanted, annotations)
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
            elif messages and not line.startswith(("hint:", "warning:", "help:")) and not re.match(
                    r"^.*?:\d+:\d+: (?:hint|warning|help): ", line):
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
    parser.add_argument("--annotations", choices=["all","trace","external"], help="verify upstream byte ranges, paths and trace messages")
    args = parser.parse_args()
    files = sorted(f for path in args.files for f in (path.rglob("*.typ") if path.is_dir() else [path]))
    cases = [case for f in files for case in sections(f, args.errors, args.stage, args.modifiers,args.annotations)]
    upstream = args.upstream.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        shutil.copytree(upstream / "tests/suite", root / "tests/suite")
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
            return [run(case, binary, root, upstream,args.annotations) for case in group]

        with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
            results = [result for batch in pool.map(run_file, grouped.values()) for result in batch]
    failures = [(n, msg) for n, msg in results if msg is not None]
    for name, reason in failures:
        print(f"{name}\t{reason}")
    print(f"Passed {len(results) - len(failures)} of {len(results)} selected {args.stage} sections", file=sys.stderr)
    return bool(failures) or not cases


if __name__ == "__main__":
    sys.exit(main())
