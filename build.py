# SPDX-FileCopyrightText: 2026 Stefan Palan
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check the plugin against the catalog's conventions, then build dist/<id>-<version>.smplugin and its .sha256.

    python build.py              check, then build
    python build.py --check      check only
    python build.py --tag v1.2.0 also check that the tag matches the version (the release workflow does this)

The package is the folder named after the id, with hyphens as underscores: id "my-plugin", package my_plugin/.
"""
import argparse
import ast
import hashlib
import re
import sys
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).parent
FIXED_TIME = (1980, 1, 1, 0, 0, 0)  # same bytes for the same files, so a rebuild gives the same hash

ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,31}$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
RANGE_RE = re.compile(r"^(>=|<=|==|<|>)\s*\d+(\.\d+){0,2}(\s*,\s*(>=|<=|==|<|>)\s*\d+(\.\d+){0,2})*$")
ENTRY_RE = re.compile(r"^v(\d+\.\d+\.\d+) \([^)]*\):\s*\S")
COMPILED = (".pyc", ".pyo", ".so", ".pyd", ".dll", ".dylib", ".exe")
ALLOWED = set(sys.stdlib_module_names) | {"PySide6"}
# The plugin's manual slides (SlideMage 1.3 and later; SlideMage's docs/PLUGIN_GUIDE.md, "Manual slides"). The same
# rules as SlideMage's manual_slides.py, which the installer applies; written out here because the release workflow
# runs without SlideMage.
MANUAL = "manual"
ID_ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"
BLOCK_RE = re.compile(r"^[3-9][a-df-z]$")
SLIDE_NAME_RE = re.compile(r"^([0-9a-z]{3})-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*$")
SNIPPET_RE = re.compile(r"^([0-9a-z]{3})-[0-9]+\.tex$")
MEDIA_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".svg"}
GENERATED_RE = re.compile(r"^(frames-[a-z0-9_]+\.pdf|colors-[a-z0-9_]+\.tex|sample\.pdf|failed\.tex)$")
CURRENT = "-current.tex"
CHANGED_VERSION_RE = re.compile(r"\\setSlideVersion\{\d+-\d+-\d+\+\}")


def package_dir(meta):
    return ROOT / str(meta.get("id", "")).replace("-", "_")


def files(meta):
    yield ROOT / "plugin.toml"
    yield ROOT / "LICENSE"
    for path in sorted(package_dir(meta).rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            yield path
    for path in sorted((ROOT / MANUAL).rglob("*")):
        if path.is_file():
            yield path


def check_manual(meta):
    """manual_block / manual_slides and the manual/ folder, as SlideMage's installer checks them; a release needs
    them."""
    block, slides = meta.get("manual_block"), meta.get("manual_slides")
    if block is None and slides is None:
        return ["plugin.toml: a release needs manual slides: manual_block, manual_slides and manual/slides/ "
                "(SlideMage's docs/PLUGIN_GUIDE.md, \"Manual slides\")"]
    if block is None or slides is None:
        return ["plugin.toml: manual_block and manual_slides go together"]
    if not isinstance(block, str) or not BLOCK_RE.match(block):
        return ["plugin.toml: manual_block is a digit 3-9 and a letter other than e, such as \"3b\""]
    if not isinstance(slides, list) or not slides or not all(isinstance(s, str) for s in slides):
        return ["plugin.toml: manual_slides must be a list of slide names"]
    problems, ids = [], set()
    for name in slides:
        match = SLIDE_NAME_RE.match(name)
        if not match or name.endswith(".tex"):
            problems.append(f"plugin.toml: manual_slides: {name!r} is not a slide name (<id>-<LANG>-<Title>)")
            continue
        slide_id = match.group(1)
        if not slide_id.startswith(block) or slide_id[2] not in ID_ALPHABET:
            problems.append(f"plugin.toml: manual_slides: {name!r} is not in the id block {block!r}")
        if slide_id in ids:
            problems.append(f"plugin.toml: manual_slides: the id {slide_id} is listed twice")
        ids.add(slide_id)
    root = ROOT / MANUAL
    present = set()
    for path in sorted(root.rglob("*")) if root.is_dir() else []:
        if path.is_dir():
            continue
        rel = path.relative_to(ROOT).as_posix()
        parts = path.relative_to(root).parts
        if parts[0] not in ("slides", "snippets", "media"):
            problems.append(f"{rel}: {MANUAL}/ holds only slides/, snippets/ and media/")
        elif parts[0] == "slides":
            if len(parts) != 2 or not path.name.endswith(CURRENT) or path.name.split("-", 1)[0] not in ids:
                problems.append(f"{rel}: a manual slide is {MANUAL}/slides/<id>-<LANG>-<Title>{CURRENT} with a listed id")
            elif CHANGED_VERSION_RE.search(path.read_text(encoding="utf-8")):
                # The manual is read-only: a "+" ("changed since this version") shows the slide as edited in the
                # user's project, with an Update version offer no one can act on.
                problems.append(f"{rel}: its \\setSlideVersion line ends in \"+\"; a manual slide ships as a version "
                                "(\\setSlideVersion{1-0-0}, no \"+\")")
            present.add(path.name)
        elif parts[0] == "snippets":
            match = SNIPPET_RE.match(path.name)
            if len(parts) != 2 or not match or match.group(1) not in ids:
                problems.append(f"{rel}: a code panel is {MANUAL}/snippets/<id>-<n>.tex with a listed id")
        elif not (path.suffix.lower() in MEDIA_SUFFIXES or (len(parts) == 2 and path.name == "alt-text.json")):
            problems.append(f"{rel}: {MANUAL}/media/ holds pictures and alt-text.json")
        elif len(parts) == 2 and GENERATED_RE.match(path.name):
            problems.append(f"{rel}: SlideMage writes this name itself; give the picture another name")
    for name in slides:
        if f"{name}{CURRENT}" not in present:
            problems.append(f"plugin.toml: manual_slides names {name}, but {MANUAL}/slides/{name}{CURRENT} is missing")
    return problems


def check_manifest(meta):
    problems = []

    def text(key, longest):
        value = meta.get(key)
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= longest:
            problems.append(f"plugin.toml: {key} must be text of 1 to {longest} characters")

    if not isinstance(meta.get("id"), str) or not ID_RE.match(meta["id"]):
        problems.append("plugin.toml: id must be 2-32 lowercase letters, digits or hyphens, starting with a letter")
    if not isinstance(meta.get("version"), str) or not VERSION_RE.match(meta["version"]):
        problems.append("plugin.toml: version must be MAJOR.MINOR.PATCH")
    text("name", 40)
    text("summary", 120)
    text("author", 200)
    text("license", 200)
    api = meta.get("api_version")
    if not isinstance(api, int) or isinstance(api, bool) or api < 1:
        problems.append("plugin.toml: api_version must be an integer of at least 1")
    if not isinstance(meta.get("requires_slidemage"), str) or not RANGE_RE.match(meta["requires_slidemage"]):
        problems.append('plugin.toml: requires_slidemage must be a version range such as ">=1.0"')
    if not isinstance(meta.get("homepage"), str) or not meta["homepage"].startswith("https://"):
        problems.append("plugin.toml: homepage must be an https URL")
    for key in ("needs", "network"):
        lines = meta.get(key)
        if not isinstance(lines, list) or not all(isinstance(s, str) and 1 <= len(s) <= 120 for s in lines):
            problems.append(f"plugin.toml: {key} must be a list of lines of 1 to 120 characters")
    return problems


def check_imports(path, package):
    """Imports other than slidemage.plugin_api, the standard library, PySide6 and the plugin's own package."""
    tree = ast.parse(path.read_bytes(), filename=str(path))
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            if node.module == "slidemage":
                names = [f"slidemage.{alias.name}" for alias in node.names]
            else:
                names = [node.module]
        else:
            continue
        for name in names:
            top = name.split(".")[0]
            if top in ALLOWED or top == package:
                continue
            if name == "slidemage.plugin_api" or name.startswith("slidemage.plugin_api."):
                continue
            problems.append(f"{path.relative_to(ROOT).as_posix()}:{node.lineno}: imports {name}")
    return problems


def check(meta, tag=None):
    problems = check_manifest(meta) + check_manual(meta)
    if tag is not None and tag != f"v{meta.get('version')}":
        problems.append(f"the tag {tag} doesn't match version {meta.get('version')!r} in plugin.toml")
    package = package_dir(meta)
    init = package / "__init__.py"
    if not init.is_file():
        problems.append(f"no package: {init.relative_to(ROOT).as_posix()} is missing")
    else:
        defined = {node.name for node in ast.parse(init.read_bytes()).body if isinstance(node, ast.FunctionDef)}
        if "activate" not in defined:
            problems.append(f"{init.relative_to(ROOT).as_posix()} defines no activate(host)")
        for path in sorted(package.rglob("*")):
            if "__pycache__" in path.parts or not path.is_file():
                continue
            if path.suffix.lower() in COMPILED:
                problems.append(f"compiled file in the package: {path.relative_to(ROOT).as_posix()}")
            elif path.suffix == ".py":
                problems += check_imports(path, package.name)
    for required in ("LICENSE", "README.md", "CHANGELOG.md"):
        if not (ROOT / required).is_file():
            problems.append(f"{required} is missing")
    if (ROOT / "CHANGELOG.md").is_file():
        versions = [m.group(1) for m in map(ENTRY_RE.match, (ROOT / "CHANGELOG.md").read_text("utf-8").splitlines())
                    if m]
        if meta.get("version") not in versions:
            problems.append(f"CHANGELOG.md has no entry starting 'v{meta.get('version')} (date, reason): '")
    return problems


def build(meta, dist=None):
    dist = ROOT / "dist" if dist is None else Path(dist)
    dist.mkdir(exist_ok=True)
    asset = dist / f"{meta['id']}-{meta['version']}.smplugin"
    with zipfile.ZipFile(asset, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files(meta):
            info = zipfile.ZipInfo(path.relative_to(ROOT).as_posix(), FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, path.read_bytes())
    digest = hashlib.sha256(asset.read_bytes()).hexdigest()
    (dist / f"{asset.name}.sha256").write_text(f"{digest}  {asset.name}\n", encoding="utf-8", newline="\n")
    print(f"{asset.name}  {digest}")
    return asset


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="check only, build nothing")
    parser.add_argument("--tag", help="the release tag, which must be v<version>")
    args = parser.parse_args(argv)
    try:
        meta = tomllib.loads((ROOT / "plugin.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        print(f"error: plugin.toml: {exc}", file=sys.stderr)
        return 1
    problems = check(meta, args.tag)
    if problems:
        print("\n".join(f"error: {problem}" for problem in problems), file=sys.stderr)
        return 1
    if not args.check:
        build(meta)
    return 0


if __name__ == "__main__":
    sys.exit(main())
