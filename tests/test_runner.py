"""The runner's parts that need no grid-doctor and no data."""

import shutil
from datetime import datetime
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
xr = pytest.importorskip("xarray")
da = pytest.importorskip("dask.array")

from recipe_runner.healpix import layout, shard_cells, stretch  # noqa: E402
from recipe_runner.settings import Target  # noqa: E402
from recipe_runner.store import Group, Store, source_file  # noqa: E402

ROOT = Path(__file__).parent.parent
EXAMPLE = ROOT / "tests" / "example" / "cmorph-cdr"
PATH = "observations/atmos/gridded/satellite/noaa-cpc/cmorph/cmorph-cdr-v1-0-wp1.zarr"

RUN = """
[run]
provider = "Example"
derived_note = "Extra note."
keepbits = { pr = 9 }
keepbits_default = 7
levels = { "mon/mean" = 8 }
check_vars = { "30min/mean" = ["pr"] }
level_type = { "mon/mean" = ["2d", "ml"] }
attrs = { download_note = "from a mirror", project = "example" }

[run.time]
"30min/mean" = ["1998-01-01T00:00", "1998-01-03T23:30"]
"mon/mean" = ["1998-01-01", "1998-12-01"]
"""

CODE = """
CALLS = []


def files(group, start, end, store=None):
    CALLS.append((group, start, end, store["name"]))
    return [f"https://example.org/data/{start:%Y%m%d%H%M}.nc", "/local/file.nc"]


def open_files(paths, group, times=None):
    return paths, times
"""


@pytest.fixture
def recipe(tmp_path: Path) -> Path:
    folder = tmp_path / "recipes" / "cmorph-cdr"
    shutil.copytree(EXAMPLE, folder)
    path = folder / "recipe.toml"
    path.write_text(path.read_text() + RUN)
    (folder / "recipe.py").write_text(CODE)
    return folder


def test_shard_cells():
    assert shard_cells(4**8, 12 * 4**10, 32) == 524288
    assert shard_cells(4**8, 12 * 4**8, 32) == 262144
    assert shard_cells(4**8, 12 * 4**7, 32) == 196608
    assert shard_cells(65536, 262144, 32, 32) == 262144


def test_group():
    group = Group("30min/mean", 10, "1998-01-01T00:00", "2025-12-31T23:30")
    assert group.time_units == "minutes since 1998-01-01 00:00:00"
    assert group.cell_methods == "time: mean area: mean"
    assert group.facets()["time_resolution"] == "PT30M"
    point = Group("1hr/point", 9, "2010-01-01T01:00", "2010-01-02")
    assert point.time_units == "hours since 2010-01-01 00:00:00"
    assert point.facets()["frequency"] == "1hrPt"
    assert point.time_stamp == "point"
    assert Group("day/sum", 9, "2010-01-01", "2010-01-02").facets()[
        "time_aggregation"
    ] == ("acc")
    assert Group("ocean/day/mean", 9, "2010-01-01", "2010-01-02").path == "ocean/day"
    with pytest.raises(ValueError):
        Group("subhr/mean", 9)


def test_source_file():
    assert source_file("https://a.org/x/y.nc").path == "a.org/x/y.nc"
    local = source_file("/work/x/y.nc")
    assert local.local and local.path == "/work/x/y.nc"


def test_target(monkeypatch):
    monkeypatch.delenv("WATERPARK_ROOT", raising=False)
    monkeypatch.setenv("WATERPARK_BUCKET", "bucket/prefix")
    target = Target.resolve("a/b.zarr", None, None)
    assert target.url == "s3://bucket/prefix/a/b.zarr"
    assert target.s3_options and "endpoint_url" in target.s3_options
    assert Target.resolve("a/b.zarr", "/data", None).url == "/data/a/b.zarr"
    assert Target.resolve("a/b.zarr", "/data", "/x.zarr").s3_options is None
    monkeypatch.delenv("WATERPARK_BUCKET")
    with pytest.raises(SystemExit):
        Target.resolve("a/b.zarr", None, None)


def test_store(recipe, tmp_path):
    store = Store(recipe, PATH, tmp_path / "work")
    assert list(store.groups) == ["30min/mean", "mon/mean"]
    assert store.groups["mon/mean"].level == 8
    assert store.groups["30min/mean"].level == 10
    assert store.raw == tmp_path / "work" / "cmorph-cdr" / "raw"
    group = store.groups["30min/mean"]
    assert len(store.times(group)) == 3 * 48
    assert len(store.times(group, "1998-01-02", 1)) == 48
    with pytest.raises(ValueError, match="no steps"):
        store.times(group, "2030-01-01", 1)
    assert store.check_vars(group) == ("pr",)

    times = store.times(group)[:16]
    files = store.files(group, times)
    assert files[0].path == "example.org/data/199801010000.nc"
    assert files[1].local
    call = store.module.CALLS[-1]
    assert call[1] == datetime(1998, 1, 1)
    assert call[2] == datetime(1998, 1, 1, 8)  # end is not included
    assert call[3] == "cmorph-cdr-v1-0"
    assert store.open(group, [Path("/a.nc")], times) == (["/a.nc"], times)

    root = store.store_attrs()
    assert root["version"] == "wp1"
    assert root["project"] == "example"  # replaced in [run.attrs]
    assert root["product"] == "gridded"
    assert root["license"] == "CC0-1.0"
    assert root["citation"] == "Cite the example"
    assert root["download_note"] == "from a mirror"
    assert root["institution"] == "Source: Example institute; converted at DKRZ"
    assert root["derived_data"].startswith("Derived data, not the original Example")
    assert root["derived_data"].endswith("Extra note.")
    assert root["bbox"] == [0.0, 360.0, -60.0, 60.0]
    assert "lossy_compression" in root
    assert "grid_id" not in root and "time_aggregation" not in root
    level = store.store_attrs(group, 10)
    assert level["grid_id"] == "healpix_l10"
    assert level["time_frequency"] == "30min"
    assert level["level_type"] == "2d"
    assert store.store_attrs(store.groups["mon/mean"])["level_type"] == ["2d", "ml"]
    assert list(root)[:5] == [
        "title",
        "source",
        "institution",
        "references",
        "source_url",
    ]


def test_store_pickles(recipe, tmp_path):
    import pickle

    store = Store(recipe, PATH, tmp_path)
    again = pickle.loads(pickle.dumps(store))  # noqa: S301
    assert again.path == store.path and again.groups == store.groups


def pyramid(levels: dict[int, int], steps: int = 16) -> dict:
    out = {}
    for level, cells in levels.items():
        data = da.zeros((steps, cells), dtype="float64", chunks=(steps, cells))
        out[level] = xr.Dataset(
            {
                "pr": (("time", "cell"), data, {"units": "kg m-2 s-1"}),
                "tas": (("time", "cell"), data, {"units": "K"}),
                "orog": (("cell",), da.zeros(cells, chunks=cells)),
            },
            coords={
                "time": np.arange(steps)
                .astype("datetime64[h]")
                .astype("datetime64[ns]"),
                "cell": np.arange(cells),
            },
        )
    return out


def test_layout():
    group = Group("1hr/mean", 9, "2000-01-01", "2000-12-31T23:00")
    levels = {9: 12 * 4**9, 8: 12 * 4**8, 5: 12 * 4**5}
    out, enc = layout(
        group,
        lambda level: {"grid_id": f"healpix_l{level}"},
        pyramid(levels),
        32,
        "chunk",
        keepbits={"pr": 9},
        keepbits_default=7,
    )
    assert enc[9]["pr"] == {
        "chunks": (16, 65536),
        "shards": (16, 524288),
        "dtype": "float32",
    }
    assert enc[8]["pr"]["shards"] == (16, 262144)
    assert enc[5]["pr"]["chunks"] == (16, 12 * 4**5)
    assert enc[9]["orog"]["chunks"] == (65536,)
    assert enc[9]["time"]["units"] == "hours since 2000-01-01 00:00:00"
    ds = out[9]
    assert ds["pr"].dtype == np.float32
    assert ds["pr"].attrs["bitround_keepbits"] == 9
    assert ds["tas"].attrs["bitround_keepbits"] == 7
    assert "bitround_keepbits" not in ds["orog"].attrs  # fixed fields stay lossless
    assert ds["orog"].attrs["cell_methods"] == "area: mean"
    assert ds["pr"].attrs["cell_methods"] == "time: mean area: mean"
    assert ds["time"].attrs["comment"] == "time stamp marks the start of the interval"
    assert ds.attrs["grid_id"] == "healpix_l9"

    times = np.arange(100).astype("datetime64[h]").astype("datetime64[ns]")
    full = stretch(out, times)
    assert full[9].sizes["time"] == 100
    assert full[9]["orog"].dims == ("cell",)


def test_layout_time_shards():
    group = Group("1hr/point", 11, "2000-01-01", "2000-12-31T23:00")
    levels = {11: 16 * 4**7, 10: 16 * 4**6}
    _, enc = layout(
        group,
        lambda level: {},
        pyramid(levels, 128),
        32,
        "shard",
        shard_steps=lambda level: 32 if level >= 11 else 128,
    )
    assert enc[11]["pr"] == {
        "chunks": (16, 65536),
        "shards": (32, 262144),
        "dtype": "float32",
    }
    assert enc[10]["pr"]["shards"] == (128, 65536)
