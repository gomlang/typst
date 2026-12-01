#!/usr/bin/env python3
"""Regenerate the CSL data from an unpacked Hayagriva 0.10.1 crate.

Usage: python3 tools/csl-archive.py <hayagriva-0.10.1 directory> [output]
The temporary converter uses the same Citationberg API as the upstream crate.
"""

import argparse
import base64
from pathlib import Path
import re
import subprocess
import tempfile
import zlib

CONVERTER = """
use std::{fs, path::PathBuf};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let root = PathBuf::from(std::env::args().nth(1).unwrap());
    for group in ["styles", "locales"] {
        fs::create_dir(group)?;
        for file in fs::read_dir(root.join("archive").join(group))? {
            let path = file?.path();
            let bytes = fs::read(&path)?;
            let xml = if group == "styles" {
                let style: citationberg::Style = ciborium::from_reader(bytes.as_slice())?;
                style.to_xml()?
            } else {
                let locale: citationberg::Locale = ciborium::from_reader(bytes.as_slice())?;
                citationberg::LocaleFile::try_from(locale).map_err(|_| "locale has no language")?.to_xml()?
            };
            fs::write(PathBuf::from(group).join(path.file_stem().unwrap()), xml)?;
        }
    }
    Ok(())
}
"""


def encode(path):
    return base64.b64encode(zlib.compress(path.read_bytes(), 9)).decode("ascii")


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("hayagriva", type=Path)
parser.add_argument("output", nargs="?", type=Path,
                    default=Path(__file__).resolve().parents[1] / "bibliography/csl/archive.goml")
args = parser.parse_args()
root = args.hayagriva.resolve()
archive = (root / "src/csl/archive.rs").read_text()
files = dict(re.findall(r'Self::(\w+) => include_bytes!\("\.\./\.\./archive/styles/(.*?)\.cbor"\)', archive))
aliases = {}
for options, kind in re.findall(r'((?:"[^"]+"\s*\|\s*)*"[^"]+") => Some\(Self::(\w+)\),', archive):
    aliases.setdefault(files[kind], []).extend(re.findall(r'"([^"]+)"', options))

with tempfile.TemporaryDirectory() as directory:
    temp = Path(directory)
    (temp / "src").mkdir()
    (temp / "Cargo.toml").write_text(
        '[package]\nname="csl-archive"\nversion="0.1.0"\nedition="2024"\n'
        '[dependencies]\ncitationberg="=0.7.0"\nciborium="0.2"\n')
    (temp / "src/main.rs").write_text(CONVERTER)
    subprocess.run(["cargo", "run", "--quiet", "--", root], cwd=temp, check=True)
    lines = ["package csl;", "",
             "// Citation Style Language data from the Hayagriva 0.10.1 archive. See NOTICE.",
             "fn style_data(name: string) -> string {", "    match name {"]
    for style, names in sorted(aliases.items()):
        pattern = " | ".join(f'"{name}"' for name in sorted(set(names)))
        lines.append(f'        {pattern} => "{encode(temp / "styles" / style)}",')
    lines.extend(['        _ => "",', '    }', '}', '',
                  'fn locale_data(lang: string) -> string {', '    match lang {'])
    for locale in sorted((temp / "locales").iterdir()):
        lines.append(f'        "{locale.name}" => "{encode(locale)}",')
    lines.extend(['        _ => "",', '    }', '}', ''])
    args.output.write_text("\n".join(lines))
