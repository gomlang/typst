#!/usr/bin/env python3
"""Run end-to-end CLI checks in a temporary project using the given binary."""
import argparse
import base64
import gzip
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET


def check(binary, root):
    env = os.environ.copy()
    env["TYPST_FEATURES"] = "html,bundle"
    env.setdefault("TYPST_ASSET_DIR", str(Path(__file__).resolve().parents[1] / "fonts/assets"))

    def run(*args):
        return subprocess.run([binary, *args], cwd=root, env=env, capture_output=True,
                              timeout=30, check=True).stdout

    def evaluate(expr, *flags):
        return json.loads(run("eval", expr, *flags))

    (root / "data.typ").write_text("#let square(x) = x*x\n")
    (root / "main.typ").write_text('#import "data.typ": square\n= Example\nA result of #square(9).')
    for ext in ("html", "pdf", "svg", "png"):
        run("compile", "main.typ", "result." + ext, "--deps", "deps.json")
        d = json.loads((root / "deps.json").read_text())
        assert set(d["inputs"]) == {"main.typ", "data.typ"} and d["outputs"] == ["result." + ext], d
    assert "81" in (root / "result.html").read_text()
    assert (root / "result.pdf").read_bytes().startswith(b"%PDF-")
    assert "<svg" in (root / "result.svg").read_text()
    assert (root / "result.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    (root / "svg-links.typ").write_text(
        'Jump <point> #link(<point>)[Local] #link("#point")[URL] '
        '#link((page: 1, x: 0pt, y: 0pt))[Position]'
    )
    run("compile", "svg-links.typ", "links.svg")
    links = ET.parse(root / "links.svg").findall(".//{http://www.w3.org/2000/svg}a")
    assert [link.get("href") for link in links] == [None, "#point", None]
    assert all(link.find("{http://www.w3.org/2000/svg}rect") is not None for link in links)
    assert evaluate('query(heading).len()', "--in", "main.typ") == 1
    assert evaluate('toml(bytes("a = -9223372036854775808")).a') == -(2**63)
    assert evaluate('yaml(bytes("1: hi"))') == {"1": "hi"}
    assert evaluate('cbor(cbor.encode((a: 1.25, b: -2)))') == {"a": 1.25, "b": -2}
    assert evaluate('lorem(4)') == "Lorem ipsum dolor sit."
    assert evaluate('numbering("1", 0)') == "0"

    (root / "trace.typ").write_text('#let fail() = panic("bad")\n#fail(\n)\n')
    for style in ("human", "short"):
        result = subprocess.run(
            [binary, "compile", "--diagnostic-format", style, "trace.typ"],
            cwd=root, env=env, text=True, capture_output=True,
        )
        assert result.returncode != 0 and "panicked with" in result.stderr, result.stderr
        if style == "short":
            assert len(result.stderr.splitlines()) == 1, result.stderr
        else:
            assert re.search(r"  while calling `fail` at .*trace\.typ:2:1\n    fail\(…\)", result.stderr), result.stderr

    (root / "bad.typ").write_text('\n\n#let broken = html.script("</script>")\n')
    for fmt, body in (("html", "#broken"), ("bundle", '#document("index.html")[#broken]')):
        (root / "import.typ").write_text('#import "bad.typ": broken\n' + body)
        result = subprocess.run(
            [binary, "compile", "--diagnostic-format", "short", "-f", fmt, "import.typ", "out." + fmt],
            cwd=root, env=env, text=True, capture_output=True,
        )
        assert result.returncode != 0, result
        assert "bad.typ:3:14: error: HTML raw text element cannot contain its own closing tag" in result.stderr, result.stderr

    (root / "bad.typ").write_text('\n\n#let broken = text("a\\u{3}b")\n')
    (root / "import.typ").write_text('#import "bad.typ": broken\nabc#broken')
    result = subprocess.run(
        [binary, "compile", "--diagnostic-format", "short", "import.typ", "out.html"],
        cwd=root, env=env, text=True, capture_output=True,
    )
    assert result.returncode != 0 and "bad.typ:3:14: error:" in result.stderr, result.stderr

    (root / "discard.typ").write_text(
        '#let hidden(it) = html.elem("mrow")[#context panic("hidden")]\n'
    )
    (root / "paged.typ").write_text('#import "discard.typ": hidden\n#show math.frac: hidden\n$ a/b $')
    result = subprocess.run(
        [binary, "compile", "--diagnostic-format", "short", "paged.typ", "discard.svg"],
        cwd=root, env=env, text=True, capture_output=True, check=True,
    )
    assert "discard.typ:1:18: warning: MathML element was ignored during paged export" in result.stderr, result.stderr
    assert not ET.parse(root / "discard.svg").findall(".//{http://www.w3.org/2000/svg}use")
    (root / "frame.typ").write_text('#html.frame[#context assert.eq(target(), "paged")]')
    run("compile", "frame.typ", "frame.html")

    (root / "formats.typ").write_text("#set page(width: 72pt, height: 72pt, margin: 0pt)\n"
                                      "#set format.png(ppi: 36)\n#set format.svg(pretty: true)\n"
                                      "#set html(pretty: true)\nHi")
    for fmt in ("png", "svg", "html"):
        run("compile", "formats.typ", "settings." + fmt)
    assert int.from_bytes((root / "settings.png").read_bytes()[16:20], "big") == 36
    assert (root / "settings.svg").read_text().count("\n") > 2
    assert (root / "settings.html").read_text().count("\n") > 2
    run("compile", "--ppi", "96", "formats.typ", "settings.png")
    assert int.from_bytes((root / "settings.png").read_bytes()[16:20], "big") == 96

    image_dir = root / "images"
    image_dir.mkdir()
    (image_dir / "leaf.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8">'
                                        '<rect width="8" height="8" fill="red"/></svg>')
    parent = ('<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8">'
              '<image href="leaf.svg" width="8" height="8"/></svg>')
    (image_dir / "parent.svgz").write_bytes(gzip.compress(parent.encode()))
    (root / "image.typ").write_text('#image("images/parent.svgz")')
    run("compile", "image.typ", "image.html", "--deps", "image-deps.json", "--timings", "trace-{n}.json")
    inputs = json.loads((root / "image-deps.json").read_text())["inputs"]
    assert set(inputs) == {"image.typ", "images/parent.svgz", "images/leaf.svg"}, inputs
    encoded = re.search(r'data:image/svg\+xml;base64,([^"]+)', (root / "image.html").read_text())[1]
    assert b"data:image/svg+xml;base64," in base64.b64decode(encoded)
    assert any(e["name"] == "compile" and e["dur"] >= 0 for e in json.loads((root / "trace-0.json").read_text()))

    packages = root / "pkgs" / "local" / "story"
    for ver in ["0.2.0", "0.10.0"]:
        pkg = packages / ver
        contents = pkg / "template"
        contents.mkdir(parents=True)
        (pkg / "typst.toml").write_text(f'[package]\nname="story"\nversion="{ver}"\n'
                                         'entrypoint="lib.typ"\n[template]\npath="template"\n'
                                         'entrypoint="main.typ"\n')
        (contents / "main.typ").write_text(ver)
    run("init", "@local/story", "story", "--package-path", "pkgs")
    assert (root / "story/main.typ").read_text() == "0.10.0"

    (root / "book.typ").write_text('#asset("assets/data.txt", "notes")\n'
                                  '#document("index.html", title: [Guide])[HTML body]\n'
                                  '#document("print.pdf")[PDF body]')
    run("compile", "--features", "html,bundle", "-f", "bundle", "book.typ", "book")
    assert (root / "book/assets/data.txt").read_text() == "notes"
    assert "HTML body" in (root / "book/index.html").read_text()
    assert (root / "book/print.pdf").read_bytes().startswith(b"%PDF-")

    watch = subprocess.Popen([binary, "watch", "--port=0", "main.typ", "live.html"], env=env,
                             cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    try:
        address = re.search(r"https?://\S+", watch.stderr.readline())[0]
        for n in [81, 82]:
            if n == 82:
                (root / "data.typ").write_text("#let square(x) = x*x + 1")
            for _ in range(100):
                out = root / "live.html"
                if out.exists() and str(n) in out.read_text():
                    break
                time.sleep(.05)
            else:
                raise AssertionError(f"watch did not export {n}")
            with urllib.request.urlopen(address, timeout=3) as response:
                data = response.read().decode()
                assert str(n) in data and "/__events" in data, data
            assert "/__events" not in out.read_text()
    finally:
        watch.terminate()
        watch.wait(timeout=3)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("binary", type=Path)
    args = ap.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        check(args.binary.resolve(), Path(directory))
    print("CLI checks passed")
