"""Prepare the fonts, packages, and standard library used by upstream snapshots."""
import os
from pathlib import Path
import shutil


def prepare(root, upstream, assets):
    shutil.copytree(upstream / "tests/suite", root / "tests/suite")
    if assets:
        shutil.copytree(assets, root / "assets")
    for pkg in (upstream / "tests/packages").iterdir():
        name, version = pkg.name.rsplit("-", 1)
        fixture = root / "tests/packages" / pkg.name
        shutil.copytree(pkg, fixture)
        alias = root / "packages/test" / name / version
        alias.parent.mkdir(parents=True, exist_ok=True)
        alias.symlink_to(fixture, target_is_directory=True)
    env = {
        **os.environ,
        "TYPST_TEST_LIBRARY": "1",
        "TYPST_PACKAGE_PATH": str(root / "packages"),
        "TYPST_IGNORE_SYSTEM_FONTS": "true",
        "TYPST_ASSET_DIR": str(Path(__file__).resolve().parents[1] / "fonts/assets"),
    }
    if assets and (assets / "fonts").is_dir():
        env["TYPST_FONT_PATHS"] = str((assets / "fonts").resolve())
    return env
