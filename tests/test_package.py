# SPDX-FileCopyrightText: 2026 Stefan Palan
# SPDX-License-Identifier: GPL-3.0-or-later
"""The package build.py makes is one SlideMage installs, its manual slides included; build.py's own manual check
(it runs without SlideMage in the release workflow) agrees with SlideMage's."""
import tomllib
import zipfile

import pytest

import build

META = tomllib.loads((build.ROOT / "plugin.toml").read_text(encoding="utf-8"))


def test_slidemage_installs_the_package_with_its_manual_slides(tmp_path, monkeypatch):
    pytest.importorskip("slidemage.manual_slides", reason="this SlideMage has no manual slides yet (1.3)")
    from slidemage import project
    from slidemage.plugins import installer

    monkeypatch.setattr(project, "config_dir", lambda: tmp_path / "config")
    asset = build.build(META, tmp_path / "dist")
    with zipfile.ZipFile(asset) as archive:
        names = archive.namelist()
    assert {f"manual/slides/{s}-current.tex" for s in META["manual_slides"]} <= set(names)
    manifest = installer.install(asset, app_version="1.3.0")
    assert manifest.id == "ollama" and manifest.manual.block == META["manual_block"]
    assert list(manifest.manual.slides) == META["manual_slides"]


def test_build_checks_the_manual_as_slidemage_does():
    manual_slides = pytest.importorskip("slidemage.manual_slides", reason="this SlideMage has no manual slides yet")

    assert build.check_manual(META) == []
    names = [p.relative_to(build.ROOT).as_posix() for p in build.files(META)]
    manual_slides.check_names([n for n in names if n.startswith("manual/")], manual_slides.read_spec(META))

    missing = dict(META, manual_slides=[*META["manual_slides"], "3bd-EN-Not-There"])
    assert any("3bd-EN-Not-There" in p for p in build.check_manual(missing))
    with pytest.raises(manual_slides.ManualError):
        manual_slides.check_names([n for n in names if n.startswith("manual/")], manual_slides.read_spec(missing))
    for wrong in ("3e", "2b", "3", "abc"):
        assert build.check_manual(dict(META, manual_block=wrong))
        with pytest.raises(manual_slides.ManualError):
            manual_slides.read_spec(dict(META, manual_block=wrong))
    assert "a release needs manual slides" in build.check_manual(
        {k: v for k, v in META.items() if not k.startswith("manual_")})[0]
