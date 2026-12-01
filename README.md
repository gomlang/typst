# Typst in GoML

This repository implements the Typst language, compiler, and exporters in GoML. The compatibility target is Typst 0.15.1 at upstream commit `c3c2ef8561d03412137b688fdd99fae4e3776acd`. The port is in development.

## Build and run

Use the stage 3 toolchain from `~/git/goml`. The paths in [goml.toml](goml.toml) refer to sibling directories in the GoML ecosystem checkout. The YAML reader uses the plain-scalar callback introduced in dependency commit `a50d58f` of `../yaml`.

```sh
~/git/goml/stage3/bin/goml build
_artifact/bin/typst eval 'range(1, 5).map(x => x * x)'
_artifact/bin/typst compile example.typ example.pdf
_artifact/bin/typst compile --features html example.typ example.html
_artifact/bin/typst compile example.typ 'page-{p}.svg'
_artifact/bin/typst query example.typ heading --field body
_artifact/bin/typst watch example.typ example.pdf --deps deps.json
```

The local GoML branch `perf/typst-loop-outcomes` contains a linker fix for repeated traversal of shared continuations in the WebAssembly interpreter. To build with that compiler, use an isolated prefix and generate the standard-library metadata with the same compiler that links Typst.

```sh
git -C ~/git/goml worktree add --detach /tmp/goml-typst-backend 89db935bd
(cd /tmp/goml-typst-backend/gomlc && ~/git/goml/stage3/bin/goml build --target-dir /tmp/goml-typst-build)
mkdir -p /tmp/goml-typst-tools/{bin,lib}
cp /tmp/goml-typst-build/bin/cmd/gomlc/gomlc ~/git/goml/stage3/bin/goml /tmp/goml-typst-tools/bin/
cp -R /tmp/goml-typst-backend/lib/{builtin,prelude,std} /tmp/goml-typst-tools/lib/
/tmp/goml-typst-tools/bin/goml __toolchain-finalize --prefix /tmp/goml-typst-tools --compiler /tmp/goml-typst-tools/bin/gomlc
/tmp/goml-typst-tools/bin/goml build
```

The binary looks for the bundled fonts in `fonts/assets` relative to its ancestors or the working directory. Set `TYPST_ASSET_DIR` to the absolute path of that directory when running a relocated binary.

## Verification

```sh
~/git/goml/stage3/bin/goml test
python3 tools/check-cli.py _artifact/bin/typst
PATH=~/git/goml/stage3/bin:$PATH python3 tools/check-parser.py --upstream ~/git/typst
PATH=~/git/goml/stage3/bin:$PATH python3 tools/check-reparse.py --upstream ~/git/typst --sample 3831
python3 tools/check-eval.py _artifact/bin/typst --upstream ~/git/typst \
    --assets /path/to/typst-dev-assets/files \
    ~/git/typst/tests/suite/{foundations,loading,scripting,syntax}
python3 tools/check-html.py _artifact/bin/typst ~/git/typst \
    --assets /path/to/typst-dev-assets/files
```

The render runner in `tools/check-render.py` also compares PNG output with upstream fixtures using Pillow.

The evaluation runner checks sections marked `eval`. It compares positive sections by default. Pass `--errors` to compare diagnostic messages for negative sections. The parser and HTML runners compare against the Rust parser and stored HTML hashes respectively. Passing one comparison establishes compatibility only for the cases and properties it checks.
