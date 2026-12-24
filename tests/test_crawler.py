"""Tests of ``recipes crawler-config``."""

from __future__ import annotations

import tomllib
from pathlib import Path

from recipe_tools.cli import main
from recipe_tools.crawler import crawler_config, entries, sections

ROOT = Path(__file__).resolve().parents[1]
LEGACY = {"eerie", "era5", "nextgems", "orcestra"}

# The sections as they were written by hand before this command existed. The
# bucket is gone: the routed public endpoint maps the first path part (the
# store kind) to the real location, read anonymously.
HAND_WRITTEN = """
[cmorph-cdr-v1-0]
root_path = "s3://observations/atmos/gridded/satellite/noaa-cpc/cmorph"
drs_format = "waterpark"
fs_type = "s3"
[cmorph-cdr-v1-0.storage_options]
anon = true
endpoint_url = "https://s3.waterpark.dkrz.de"

[gpm-imerg-final-v07b]
root_path = "s3://observations/atmos/gridded/satellite/nasa-gsfc/gpm-imerg"
drs_format = "waterpark"
fs_type = "s3"
[gpm-imerg-final-v07b.storage_options]
anon = true
endpoint_url = "https://s3.waterpark.dkrz.de"

[ceres-syn1deg-ed4b]
root_path = "s3://observations/atmos/gridded/satellite/nasa-larc/ceres"
drs_format = "waterpark"
fs_type = "s3"
[ceres-syn1deg-ed4b.storage_options]
anon = true
endpoint_url = "https://s3.waterpark.dkrz.de"

[icon-dream-global-v1]
root_path = "s3://reanalysis/atmos/dwd/icon-dream"
drs_format = "waterpark"
fs_type = "s3"
[icon-dream-global-v1.storage_options]
anon = true
endpoint_url = "https://s3.waterpark.dkrz.de"
"""


def test_sections_match_the_hand_written_config():
    expected = tomllib.loads(HAND_WRITTEN)
    names = ["cmorph-cdr", "gpm-imerg", "ceres-syn1deg", "icon-dream-global"]
    assert sections(entries(ROOT, names, LEGACY)) == expected


def test_whole_file_parses_and_has_the_dialect():
    data = tomllib.loads(crawler_config(ROOT, [], LEGACY))
    dialect = data.pop("drs_settings")["dialect"]["waterpark"]
    assert dialect["path_specs"]["version_pattern"] == r"-(?P<version>wp\d+)\.zarr$"
    assert "cmorph-cdr-v1-0" in data
    nukleus = [name for name in data if name.startswith("nukleus-")]
    assert len(nukleus) == 34
    # stores of several names share a folder: root_path is the store itself
    one = data["nukleus-clmcom-btu-era5"]
    assert one["root_path"] == (
        "s3://regional/atmos/cordex/ceu-3/evaluation/nukleus-clmcom-btu-era5-wp1.zarr"
    )
    # the same name in several experiments gets the experiment added
    assert "nukleus-clmcom-btu-ec-earth3-veg-historical" in data
    for section in data.values():
        assert section["storage_options"] == {
            "anon": True,
            "endpoint_url": "https://s3.waterpark.dkrz.de",
        }


def test_command_writes_a_file(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("WATERPARK_S3_ENDPOINT", raising=False)
    out = tmp_path / "crawler.toml"
    args = ["crawler-config", "--root", str(ROOT), "-o", str(out), "cmorph-cdr"]
    assert main(args) == 0
    section = tomllib.loads(out.read_text())["cmorph-cdr-v1-0"]
    assert section["root_path"] == (
        "s3://observations/atmos/gridded/satellite/noaa-cpc/cmorph"
    )
    assert section["storage_options"]["endpoint_url"] == "https://s3.waterpark.dkrz.de"
    assert main(["crawler-config", "--root", str(ROOT), "cmorph-cdr"]) == 0
    assert "[cmorph-cdr-v1-0]" in capsys.readouterr().out


def test_endpoint_can_be_changed(tmp_path):
    out = tmp_path / "crawler.toml"
    args = ["crawler-config", "--root", str(ROOT), "-o", str(out), "cmorph-cdr"]
    assert main([*args, "--endpoint", "https://example.org"]) == 0
    options = tomllib.loads(out.read_text())["cmorph-cdr-v1-0"]["storage_options"]
    assert options == {"anon": True, "endpoint_url": "https://example.org"}


def test_legacy_recipes_have_no_stores(capsys):
    assert main(["crawler-config", "--root", str(ROOT), "era5"]) == 2
    assert "old format" in capsys.readouterr().err
