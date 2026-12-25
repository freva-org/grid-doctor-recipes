"""Tests of ``recipes crawler-config``."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from recipe_tools.cli import main
from recipe_tools.crawler import (
    crawler_config,
    discover,
    discovered_config,
    entries,
    excluded_buckets,
    path_facets,
    sections,
)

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
[cmorph-cdr-v1-0.defaults]
data_type = "observations"
product = "cmorph"
realm = "atmos"

[gpm-imerg-final-v07b]
root_path = "s3://observations/atmos/gridded/satellite/nasa-gsfc/gpm-imerg"
drs_format = "waterpark"
fs_type = "s3"
[gpm-imerg-final-v07b.storage_options]
anon = true
endpoint_url = "https://s3.waterpark.dkrz.de"
[gpm-imerg-final-v07b.defaults]
data_type = "observations"
product = "gpm-imerg"
realm = "atmos"

[ceres-syn1deg-ed4b]
root_path = "s3://observations/atmos/gridded/satellite/nasa-larc/ceres"
drs_format = "waterpark"
fs_type = "s3"
[ceres-syn1deg-ed4b.storage_options]
anon = true
endpoint_url = "https://s3.waterpark.dkrz.de"
[ceres-syn1deg-ed4b.defaults]
data_type = "observations"
product = "ceres"
realm = "atmos"

[icon-dream-global-v1]
root_path = "s3://reanalysis/atmos/dwd/icon-dream"
drs_format = "waterpark"
fs_type = "s3"
[icon-dream-global-v1.storage_options]
anon = true
endpoint_url = "https://s3.waterpark.dkrz.de"
[icon-dream-global-v1.defaults]
data_type = "reanalysis"
product = "icon-dream"
realm = "atmos"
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
    monkeypatch.delenv("WATERPARK_CRAWL_ENDPOINT", raising=False)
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


class FakeS3:
    """Listings of a few buckets, one level per call, like the endpoint."""

    def __init__(self, keys: list[str]) -> None:
        self.keys = keys
        self.listed: list[str] = []

    def ls(self, path: str, detail: bool = True, refresh: bool = False) -> list:
        assert ".zarr" not in path, f"listed inside a store: {path}"
        self.listed.append(path)
        prefix = f"{path}/" if path else ""
        children: dict[str, str] = {}
        for key in self.keys:
            if key.startswith(prefix):
                head, _, tail = key[len(prefix) :].partition("/")
                children.setdefault(prefix + head, "directory" if tail else "file")
        return [{"name": n, "type": t} for n, t in sorted(children.items())]


STORE_KEYS = [
    # one kind, two versions: the folder is the root
    "observations/atmos/gridded/satellite/x/prod/prod-v1-wp1.zarr/zarr.json",
    "observations/atmos/gridded/satellite/x/prod/prod-v1-wp2.zarr/zarr.json",
    # two kinds in one folder, again in a second folder: one section per kind
    "regional/atmos/cordex/d/hist/run-a-wp1.zarr/zarr.json",
    "regional/atmos/cordex/d/hist/run-b-wp1.zarr/zarr.json",
    "regional/atmos/cordex/d/hist/run-b-wp2.zarr/zarr.json",
    "regional/atmos/cordex/d/ssp/run-a-wp1.zarr/zarr.json",
    "regional/atmos/cordex/d/ssp/run-b-wp1.zarr/zarr.json",
    # an old store without a version, next to a file
    "reanalysis/atmos/old/old-store.zarr/zarr.json",
    "reanalysis/atmos/old/README.md",
    # left out
    "scratch/atmos/junk-wp1.zarr/zarr.json",
]


def test_discovery_finds_every_kind():
    fs = FakeS3(STORE_KEYS)
    stores, others = discover(fs, {"scratch"})
    assert len(stores) == 8
    assert others["reanalysis/atmos/old"] is True
    assert not any(path.startswith("scratch") for path in fs.listed)
    table = sections(stores, others=others)
    roots = {name: s["root_path"] for name, s in table.items()}
    assert roots == {
        "prod-v1": "s3://observations/atmos/gridded/satellite/x/prod",
        "run-a-hist": "s3://regional/atmos/cordex/d/hist/run-a-wp1.zarr",
        "run-b-hist": "s3://regional/atmos/cordex/d/hist/run-b-wp2.zarr",
        "run-a-ssp": "s3://regional/atmos/cordex/d/ssp/run-a-wp1.zarr",
        "run-b-ssp": "s3://regional/atmos/cordex/d/ssp/run-b-wp1.zarr",
        "old-store": "s3://reanalysis/atmos/old/old-store.zarr",
    }
    assert table["prod-v1"]["storage_options"] == {
        "anon": True,
        "endpoint_url": "https://s3.waterpark.dkrz.de",
    }


def test_discovered_config_parses():
    data = tomllib.loads(discovered_config(ROOT, FakeS3(STORE_KEYS), set()))
    assert "drs_settings" in data
    assert "junk" in data  # nothing excluded
    with pytest.raises(ValueError, match="no stores"):
        discovered_config(ROOT, FakeS3([]), set())


def test_excluded_buckets(tmp_path):
    path = tmp_path / "excluded.txt"
    path.write_text("# comment\nscratch  # old\n\n  test\n")
    assert excluded_buckets(path) == {"scratch", "test"}
    with pytest.raises(ValueError, match="no bucket list"):
        excluded_buckets(tmp_path / "missing.txt")


def test_missing_bucket_list_is_an_error(tmp_path, capsys):
    args = ["crawler-config", "--root", str(ROOT), "--discover"]
    assert main([*args, "--exclude-buckets", str(tmp_path / "missing.txt")]) == 2
    assert "no bucket list" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("path", "facets"),
    [
        (
            "observations/atmos/gridded/satellite/noaa-cpc/cmorph/cmorph-cdr-v1-0-wp1.zarr",
            {"data_type": "observations", "product": "cmorph", "realm": "atmos"},
        ),
        (
            "reanalysis/land/ecmwf/era5-land/era5-land-wp0.zarr",
            {"data_type": "reanalysis", "product": "era5-land", "realm": "land"},
        ),
        (
            "regional/atmos/cordex/ceu-3/evaluation/nukleus-gerics-era5-wp1.zarr",
            {"data_type": "regional", "product": "nukleus", "realm": "atmos"},
        ),
        (
            "global/atmos/nextgems/cycle4/icon-ngc4008-wp1.zarr",
            {"data_type": "global", "product": "nextgems", "realm": "atmos"},
        ),
    ],
)
def test_path_facets(path, facets):
    assert path_facets(path) == facets


def test_every_section_has_the_path_facets():
    data = tomllib.loads(crawler_config(ROOT, [], LEGACY))
    data.pop("drs_settings")
    assert {s["defaults"]["product"] for s in data.values()} == {
        "cmorph",
        "gpm-imerg",
        "ceres",
        "icon-dream",
        "nukleus",
    }
    assert data["nukleus-gerics-era5"]["defaults"] == {
        "data_type": "regional",
        "product": "nukleus",
        "realm": "atmos",
    }
