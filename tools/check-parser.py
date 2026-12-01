#!/usr/bin/env python3
"""Compare GoML parser syntax trees and diagnostics to upstream typst-syntax."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

GOML = """
package main;
use module::parser;
use std::env;
use std::fs;

fn dump(node: parser::Node, parts: Vec[string]) {
    parts.push(node.kind + ":" + node.start.to_string() + "-" + node.end.to_string());
    for child in node.children { dump(child, parts); }
    parts.push(")");
}
fn main() {
    let files = env::args();
    for i in 1..files.len() {
        let Ok(source) = fs::read_file_structured(files[i]) else { return; };
        let parts = Vec::new();
        let root = parser::parse(source);
        dump(root, parts);
        let diags = parser::diagnostics(source,root);
        for severity in [true,false] {
            for d in diags {
                if d.is_error == severity {
                    parts.push(if severity {"Error:"} else {"Warning:"});
                    parts.push(d.start.to_string()+"-"+d.end.to_string());
                    parts.push(d.message);
                    for h in d.hints {parts.push("Hint:"+h.start.to_string()+"-"+h.end.to_string()); parts.push(h.message);}
                }
            }
        }
        println(parts.join(" "));
    }
}
"""
RUST = """
use std::fmt::Write;
use typst_syntax::{FileId, Source, SyntaxNode, DiagSpan, DiagSpanKind};

fn dump(n: &SyntaxNode, start: usize, output: &mut String) {
    write!(output, "{:?}:{}-{} ", n.kind(), start, start + n.len()).unwrap();
    let mut at = start;
    for child in n.children() {
        dump(child, at, output);
        at += child.len();
    }
    output.push_str(") ");
}
fn span(source: &Source, s: DiagSpan) -> String {
    match s.get() {
        DiagSpanKind::Number {num, sub_range, ..} => {
            let r = source.range(num, sub_range).unwrap();
            format!("{}-{}",r.start,r.end)
        },
        DiagSpanKind::Detached => "-1--1".to_owned(),
        DiagSpanKind::Range {range, ..} => format!("{}-{}",range.start,range.end),
    }
}
fn main() {
    for file in std::env::args_os().skip(1) {
        let mut output = String::new();
        let source = Source::new(FileId::new_for_test("fixture.typ"), std::fs::read_to_string(file).unwrap());
        dump(source.root(), 0, &mut output);
        let (errors,warnings) = source.root().errors_and_warnings();
        for d in errors.into_iter().chain(warnings) {
            write!(output,"{}: {} {} ",if d.is_error {"Error"} else {"Warning"},span(&source,d.span),d.message).unwrap();
            for h in d.hints {write!(output,"Hint:{} {} ",span(&source,h.span),h.v).unwrap();}
        }
        println!("{}", output.trim_end());
    }
}
"""
HEADER = re.compile(r"(?m)^--- +([^ \r\n]+)[^\n]*?---[^\n]*(?:\n|$)")
NOTE = re.compile(r"^ *// (?:Error|Hint|Warning|Trace):")


def fixtures(files):
    for path in files:
        source = path.read_bytes().decode()
        headers = list(HEADER.finditer(source))
        for i, header in enumerate(headers):
            end = headers[i + 1].start() if i + 1 < len(headers) else len(source)
            lines = source[header.end():end].split("\n")
            if lines[-1] == "":
                lines.pop()
            # Upstream removes note lines before constructing its Source.
            body = "".join(line.removesuffix("\r") + "\n" for line in lines if not NOTE.match(line))
            yield header[1], body


def build_probes(upstream, work, packages=("syntax", "parser"), goml=GOML, rust=RUST, name="parseoracle"):
    repo = Path(__file__).resolve().parents[1]
    for package in packages:
        directory = work / package
        directory.mkdir()
        for src in (repo / package).glob("*.goml"):
            if not src.name.endswith("_test.goml"):
                shutil.copy(src, directory)
    (work / "goml.toml").write_text('[module]\npath = "ecosystem::typst"\n')
    (work / "main.goml").write_text(goml)
    subprocess.run(["goml", "build"], cwd=work, check=True)

    crate = upstream / "crates/typst-syntax"
    (work / "Cargo.toml").write_text(
        f'[package]\nname="{name}"\nversion="0.1.0"\nedition="2024"\n'
        f'[dependencies]\ntypst-syntax={{path={json.dumps(str(crate))}}}\n'
    )
    (work / "src").mkdir()
    (work / "src/main.rs").write_text(rust)
    shutil.copy(upstream / "Cargo.lock", work / "Cargo.lock")
    subprocess.run(["cargo", "build", "--ignore-rust-version"], cwd=work, check=True)
    target = work / os.environ.get("CARGO_TARGET_DIR", "target")
    return work / "_artifact/bin/typst", target / "debug" / name


def compare(paths, local, upstream, folder):
    passed = 0
    cases = list(fixtures(paths))
    for offset in range(0, len(cases), 32):
        batch = cases[offset:offset + 32]
        files = []
        for i, (_, source) in enumerate(batch):
            path = folder / f"input-{i}.typ"
            path.write_bytes(source.encode())
            files.append(path)
        expected = subprocess.check_output([upstream, *files], text=True).splitlines()
        actual = subprocess.check_output([local, *files], text=True).splitlines()
        for (name, _), want, got in zip(batch, expected, actual, strict=True):
            if want == got:
                passed += 1
            else:
                wanted, found = want.split(), got.split()
                where = next(i for i in range(max(len(wanted), len(found)))
                             if wanted[i:i+1] != found[i:i+1])
                print(f"{name}\texpected {' '.join(wanted[where:where+4])}"
                      f"\tgot {' '.join(found[where:where+4])}")
    print(f"Matched {passed}/{len(cases)} syntax trees and diagnostics", file=sys.stderr)
    return bool(cases) and passed == len(cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("files", type=Path, nargs="*")
    args = parser.parse_args()
    upstream = args.upstream.resolve()
    paths = args.files or [upstream / "tests/suite"]
    files = sorted(f for path in paths for f in (path.rglob("*.typ") if path.is_dir() else [path]))
    with TemporaryDirectory(prefix="typst-parser-") as temp:
        work = Path(temp)
        local, reference = build_probes(upstream, work)
        return int(not compare(files, local, reference, work))


if __name__ == "__main__":
    sys.exit(main())
