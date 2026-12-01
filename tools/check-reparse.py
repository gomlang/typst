#!/usr/bin/env python3
"""Compare edited syntax trees, reparsed ranges and stable span numbers to Rust Typst."""
import argparse
import ast
from pathlib import Path
import random
import re
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory

support = runpy.run_path(str(Path(__file__).with_name("check-parser.py")))
GOML = """
package main;
use module::source;
use std::env;
use std::fs;
use std::num;
fn main() {
    let args = env::args();
    let mut i = 1;
    while i < args.len() {
        let Ok(text) = fs::read_file_structured(args[i]) else { return; };
        let start = num::parse_int_bits(args[i+1],10,64).unwrap_or(0).to_isize();
        let end = num::parse_int_bits(args[i+2],10,64).unwrap_or(0).to_isize();
        let changed = source::Source::new("fixture.typ",text).edit(start,end,args[i+3]);
        let out = Vec::from_array([f"{changed.reparsed_range.0}-{changed.reparsed_range.1}"]);
        for e in changed.entries {
            out.push(f"{e.node.kind}:{e.node.start}-{e.node.end}:{e.span.number}");
        }
        println(out.join(" "));
        i += 4;
    }
}
"""
RUST = """
use std::fmt::Write;
use typst_syntax::{FileId, Source, SyntaxNode};
fn dump(node: &SyntaxNode, start: usize, out: &mut String) {
    let number = node.span().into_raw().get() & ((1 << 48) - 1);
    write!(out, " {:?}:{}-{}:{}", node.kind(), start, start+node.len(),number).unwrap();
    let mut at = start;
    for child in node.children() { dump(child, at, out); at += child.len(); }
}
fn main() {
    let args: Vec<_> = std::env::args().skip(1).collect();
    for args in args.chunks_exact(4) {
        let mut source = Source::new(FileId::new_for_test("fixture.typ"), std::fs::read_to_string(&args[0]).unwrap());
        let range = source.edit(args[1].parse().unwrap()..args[2].parse().unwrap(), &args[3]);
        let mut out = format!("{}-{}",range.start,range.end);
        dump(source.root(),0,&mut out);
        println!("{out}");
    }
}
"""


def cases(upstream, count):
    rust = (upstream / "crates/typst-syntax/src/reparser.rs").read_text()
    string = r'"(?:[^"\\]|\\.)*"'
    pattern = rf'test\(\s*({string}),\s*Edit::(End|\w+\((?:{string}|[\d.]+)\)),\s*({string}),'
    for i, (src, edit, replacement) in enumerate(re.findall(pattern, rust)):
        text, replacement = map(ast.literal_eval, (src, replacement))
        if edit.startswith(("Match(", "After(")):
            arg = ast.literal_eval(edit[edit.index("(") + 1:-1]).encode()
            a = text.encode().index(arg)
            b = a + len(arg)
            if edit.startswith("After("):
                a = b
        elif edit.startswith("Range("):
            a, b = map(int, edit[6:-1].split(".."))
        elif edit.startswith("At("):
            a = b = int(edit[3:-1])
        else:
            a = b = len(text.encode())
        yield f"upstream-{i}", text, a, b, replacement
    for depth in (10, 19, 20, 21, 22, 30, 50, 51, 62, 63, 100, 127):
        for code in (True, False):
            center = "A;B" if code else "A~B"
            text = "#" + "{" * depth + center + "}" * depth if code else "#[" * depth + " " + center + " " + "]" * depth
            i = text.index(center)
            edits = [(1,2,"1"),(0,3,"2"),(0,3,center),(0,3,"B;C" if code else "3~B"),(1,1,"3"),
                     (1,1,";5" if code else "~4"),(2,2,"6;" if code else "5~")]
            if code:
                edits.append((1,2,"+"))
            for j,(a,b,replacement) in enumerate(edits):
                yield f"nested-{code}-{depth}-{j}", text, i+a, i+b, replacement
    rng = random.Random(372341)
    suite = sorted((upstream / "tests/suite").rglob("*.typ"))
    for name, text in rng.sample(list(support["fixtures"](suite)), count):
        start = rng.randrange(len(text) + 1)
        end = min(len(text), start + rng.choice([0, 1, 3]))
        yield name, text, len(text[:start].encode()), len(text[:end].encode()), rng.choice(["", "x", "]", "#{", "\n", "Δ"])


def compare(all_cases, actual, expected, temp):
    scores = [0,0,0]
    for offset in range(0,len(all_cases),16):
        batch = all_cases[offset:offset+16]
        args = []
        for i,(_,src,a,b,ins) in enumerate(batch):
            file = temp / f"input-{i}.typ"
            file.write_bytes(src.encode())
            args.extend([str(file),str(a),str(b),ins])
        got = subprocess.check_output([actual,*args],text=True).splitlines()
        want = subprocess.check_output([expected,*args],text=True).splitlines()
        for case, lhs, rhs in zip(batch,got,want,strict=True):
            a, b = lhs.split(), rhs.split()
            tree = [n.rpartition(":")[0] for n in a[1:]] == [n.rpartition(":")[0] for n in b[1:]]
            status = (tree, a[0] == b[0], a[1:] == b[1:])
            scores = [score + matched for score,matched in zip(scores,status)]
            if not all(status):
                print(f"{case[0]}\ttree={tree} range={a[0]} expected={b[0]} spans={status[2]}")
    print(f"{len(all_cases)} edits: trees {scores[0]}, ranges {scores[1]}, exact numbered trees {scores[2]}",file=sys.stderr)
    return min(scores) == len(all_cases)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--upstream",type=Path,required=True)
    ap.add_argument("--sample",type=int,default=128)
    args = ap.parse_args()
    upstream = args.upstream.resolve()
    with TemporaryDirectory(prefix="typst-reparse-") as directory:
        temp = Path(directory)
        local, reference = support["build_probes"](upstream,temp,("syntax","parser","source"),GOML,RUST,"reparseoracle")
        return int(not compare(list(cases(upstream,args.sample)),local,reference,temp))


if __name__ == "__main__":
    sys.exit(main())
