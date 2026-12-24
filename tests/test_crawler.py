"""Tests of ``recipes crawler-config``."""

from __future__ import annotations

import tomllib
from pathlib import Path

from recipe_tools.cli import main
from recipe_tools.crawler import KEY, SECRET, crawler_config, entries, sections

ROOT = Path(__file__).resolve().parents[1]
LEGACY = {"eerie", "era5", "nextgems", "orcestra"}

# The sections as they were written by hand before this command existed, with
# the bucket replaced. The profile there is now key and secret from the
# environment.
HAND_WRITTEN = """
[cmorph-cdr-v1-0]
root_path = "s3://test-bucket/observations/atmos/gridded/satellite/noaa-cpc/cmorph"
drs_format = "waterpark"
fs_type = "s3"
[cmorph-cdr-v1-0.storage_options]
endpoint_url = "https://s3.dkrz.cloud"

[gpm-imerg-final-v07b]
root_path = "s3://test-bucket/observations/atmos/gridded/satellite/nasa-gsfc/gpm-imerg"
drs_format = "waterpark"
fs_type = "s3"
[gpm-imerg-final-v07b.storage_options]
endpoint_url = "https://s3.dkrz.cloud"

[ceres-syn1deg-ed4b]
root_path = "s3://test-bucket/observations/atmos/gridded/satellite/nasa-larc/ceres"
drs_format = "waterpark"
fs_type = "s3"
[ceres-syn1deg-ed4b.storage_options]
endpoint_url = "https://s3.dkrz.cloud"

[icon-dream-global-v1]
root_path = "s3://test-bucket/reanalysis/atmos/dwd/icon-dream"
drs_format = "waterpark"
fs_type = "s3"
[icon-dream-global-v1.storage_options]
endpoint_url = "https://s3.dkrz.cloud"
"""


def test_sections_match_the_hand_written_config():
    expected = tomllib.loads(HAND_WRITTEN)
    names = ["cmorph-cdr", "gpm-imerg", "ceres-syn1deg", "icon-dream-global"]
    table = sections(entries(ROOT, names, LEGACY), "test-bucket")
    for section in expected.values():
        section["storage_options"] |= {"key": KEY, "secret": SECRET}
    assert table == expected


def test_whole_file_parses_and_has_the_dialect():
    data = tomllib.loads(crawler_config(ROOT, [], LEGACY, "test-bucket"))
    dialect = data.pop("drs_settings")["dialect"]["waterpark"]
    assert dialect["path_specs"]["version_pattern"] == r"-(?P<version>wp\d+)\.zarr$"
    assert "cmorph-cdr-v1-0" in data
    nukleus = [name for name in data if name.startswith("nukleus-")]
    assert len(nukleus) == 34
    # stores of several names share a folder: root_path is the store itself
    one = data["nukleus-clmcom-btu-era5"]
    assert one["root_path"] == (
        "s3://test-bucket/regional/atmos/cordex/ceu-3/evaluation/"
        "nukleus-clmcom-btu-era5-wp1.zarr"
    )
    # the same name in several experiments gets the experiment added
    assert "nukleus-clmcom-btu-ec-earth3-veg-historical" in data
    assert all(s["storage_options"]["key"] == KEY for s in data.values())


def test_command_writes_a_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("WATERPARK_BUCKET", "env-bucket")
    out = tmp_path / "crawler.toml"
    args = ["crawler-config", "--root", str(ROOT), "-o", str(out), "cmorph-cdr"]
    assert main(args) == 0
    data = tomllib.loads(out.read_text())
    assert data["cmorph-cdr-v1-0"]["root_path"].startswith("s3://env-bucket/")
    assert main(["crawler-config", "--root", str(ROOT), "cmorph-cdr"]) == 0
    assert "[cmorph-cdr-v1-0]" in capsys.readouterr().out


def test_command_needs_a_bucket(monkeypatch, capsys):
    monkeypatch.delenv("WATERPARK_BUCKET", raising=False)
    assert main(["crawler-config", "--root", str(ROOT), "--bucket", ""]) == 2
    assert "no bucket" in capsys.readouterr().err
    assert main(["crawler-config", "--root", str(ROOT), "--bucket", "b", "era5"]) == 2
