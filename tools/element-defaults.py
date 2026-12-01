#!/usr/bin/env python3
"""Generate element style defaults from a reference Typst executable."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import subprocess
import tempfile
import textwrap


ENCODE = """#let encode(v) = {
  let t = type(v)
  let data = if t == length { (v.abs.pt(), v.em) }
  else if t == relative { (float(v.ratio), v.length.abs.pt(), v.length.em) }
  else if t == ratio { float(v) }
  else if t == angle { v.rad() }
  else if t == dictionary { v.pairs().map(p => (p.first(), encode(p.last()))) }
  else if t == array { v.map(encode) }
  else if t == content { (repr(v.func()), encode(v.fields())) }
  else if t == color { (repr(v.space()), v.components().map(float)) }
  else if t == stroke {
    let fields = (:)
    for (key, val) in (paint: v.paint, thickness: v.thickness, cap: v.cap,
                       join: v.join, dash: v.dash, miter-limit: v.miter-limit).pairs() {
      if val != auto { fields.insert(key, val) }
    }
    encode(fields)
  }
  else if t == int or t == bool or t == str or t == float { v }
  else { repr(v) }
  (repr(t), data)
}
"""


def probe(binary, keys):
    with tempfile.TemporaryDirectory() as folder:
        src = Path(folder) / "defaults.typ"
        src.write_text(ENCODE + "#context metadata((" + ", ".join(f"encode({k})" for k in keys) + ",))")
        proc = subprocess.run([binary, "query", "--features", "html,bundle,a11y-extras", src,
                               "metadata", "--field", "value", "--one"], capture_output=True, text=True)
    if proc.returncode == 0:
        return dict(zip(keys, json.loads(proc.stdout), strict=True))
    if len(keys) == 1:
        if any(s in proc.stderr.splitlines()[0] for s in (
            "does not contain", "unknown variable", "cannot access fields", "unknown symbol",
        )):
            return {}
        raise ValueError(f"{keys[0]}: {proc.stderr}")
    mid = len(keys) // 2
    return probe(binary, keys[:mid]) | probe(binary, keys[mid:])


def quote(s):
    return json.dumps(s, ensure_ascii=False)


def vector(items):
    return "Vec::from_array([" + ", ".join(items) + "])" if items else "Vec::new()"


def entries(items):
    return vector(['Entry { key: ' + quote(k) + ', value: ' + expression(v) + ' }' for k, v in items])


def expression(pair):
    typ, v = pair
    if typ in ("type(auto)", "type(none)"):
        return "Value::" + v.capitalize()
    if typ in ("bool", "int", "float", "angle", "ratio", "str"):
        return f"Value::{typ.capitalize()}({json.dumps(v, ensure_ascii=False)})"
    if typ in ("length", "relative"):
        return f"Value::{typ.capitalize()}(" + ", ".join(map(str, v)) + ")"
    if typ == "dictionary":
        return "Value::Dict(" + entries(v) + ")"
    if typ == "array":
        return "Value::Array(" + vector(list(map(expression, v))) + ")"
    if typ == "direction":
        return f"Value::Direction({quote(v)})"
    if typ == "alignment":
        axes = v.split(" + ")
        x = next((k for k in axes if k in ('left', 'right', 'center', 'start', 'end')), '')
        y = next((k for k in axes if k in ('top', 'horizon', 'bottom')), '')
        assert int(bool(x)) + int(bool(y)) == len(axes)
        return f"Value::Alignment({quote(x)}, {quote(y)})"
    if typ == "color":
        space, components = v
        if space == "luma":
            lightness, alpha = components
            return f'Value::Color(channels("luma", {lightness}, 0.0, 0.0, {alpha}))'
        assert space == "rgb"
        return "rgb_color(" + ", ".join(map(str, components)) + ")"
    if typ == "stroke":
        return "Value::Stroke(" + entries(v[1]) + ")"
    if typ == "selector" and v == "heading":
        return 'Value::Selector("~base", Vec::from_array([Entry { key: "args", value: Value::Array(Vec::from_array([Value::Builtin("heading")])) }]))'
    if typ == "content":
        name, (_, fields) = v
        if name == "text":
            return "Value::Content(Vec::from_array([text_element(" + quote(dict(fields)["text"][1]) + ")]))"
        kids = []
        if "body" in dict(fields):
            _, (child, (_, child_fields)) = dict(fields)["body"]
            assert child == "text"
            kids.append("text_element(" + quote(dict(child_fields)["text"][1]) + ")")
        return ('Value::Content(Vec::from_array([Element { name: ' + quote(name)
                + ', text: "", fields: ' + entries(fields) + ', children: ' + vector(kids) + ' }]))')
    raise ValueError(pair)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("binary", type=Path)
    args = cli.parse_args()
    fields = (Path(__file__).resolve().parents[1] / "values/element_fields.goml").read_text()
    owners = {"equation": "math.equation", "artifact": "pdf.artifact"}
    keys = [f"{owners.get(name, name)}.{key}" for name, fields in re.findall(
        r'"([\w.-]+)" => Some\("([^"]*)"\)', fields) for key in fields.split()]
    batches = [keys[i:i+16] for i in range(0, len(keys), 16)]
    groups = defaultdict(list)
    with ThreadPoolExecutor(4) as pool:
        for batch in pool.map(lambda ks: probe(args.binary.resolve(), ks), batches):
            for k, val in batch.items():
                if val[0] != "function":  # Nested element constructors are resolved by builtin_field.
                    groups[expression(val)].append(k)
    if not any("text.size" in names for names in groups.values()):
        raise ValueError("reference CLI did not provide contextual element fields")
    print("// Generated by tools/element-defaults.py from the reference Typst executable.")
    print("package values;\n\npub fn default_setting(setting: string) -> Option[Value] {\n    match setting {")
    for expr, names in sorted(groups.items()):
        labels = " | ".join(map(quote, sorted(names)))
        lines = textwrap.wrap(labels, width=96, break_long_words=False, break_on_hyphens=False)
        print("        " + "\n            ".join(lines) + " => Some(" + expr + "),")
    print("        _ => Option::None,\n    }\n}")


if __name__ == "__main__":
    main()
