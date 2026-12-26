"""The [display] table and the picture drawn from it."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from recipe_tools.display import SIZE, STYLES, card_size, picture_store, style_for
from recipe_tools.recipe import check_recipe

np = pytest.importorskip("numpy")
xr = pytest.importorskip("xarray")
pytest.importorskip("cartopy")
nested = pytest.importorskip("healpix_geo").nested

from recipe_runner import card  # noqa: E402

ROOT = Path(__file__).parent.parent
EXAMPLE = ROOT / "tests" / "example" / "cmorph-cdr"
PATH = "observations/atmos/gridded/satellite/noaa-cpc/cmorph/cmorph-cdr-v1-0-wp1.zarr"
RUN = """
[run.time]
"30min/mean" = ["2019-09-01T00:00", "2019-09-02T23:30"]
"mon/mean" = ["2019-01-01", "2019-12-01"]
"""
# files() points to one local file; open_files() opens it.
CODE = """
from pathlib import Path


def files(group, start, end):
    return [str(Path(__file__).parent / "source.nc")]


def open_files(paths, group):
    import xarray as xr

    return xr.open_dataset(paths[0])
"""


@pytest.fixture
def recipe(tmp_path: Path) -> Path:
    folder = tmp_path / "recipes" / "cmorph-cdr"
    shutil.copytree(EXAMPLE, folder)
    (folder / "recipe.py").write_text(CODE)
    return folder


@pytest.fixture(autouse=True)
def _fresh_module():
    yield
    sys.modules.pop("recipe_cmorph_cdr", None)


def add(folder: Path, text: str, run: str = RUN) -> None:
    path = folder / "recipe.toml"
    path.write_text(path.read_text() + run + text)


def rain(lon, lat):
    """More in the north than in the south, and a wet spot at 100 E, 30 N."""
    spot = np.exp(-((lon - 100) ** 2 + (lat - 30) ** 2) / 200)
    return ((lat + 90) / 180 + 20 * spot) / 3600


def test_defaults_need_nothing(recipe):
    add(recipe, "")
    report = check_recipe(recipe)
    assert report.errors == []


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('[display]\ntitel = "x"', "does not know 'titel'"),
        ('[display]\ntitle = ""', "'title' must be a text"),
        (f'[display]\nsummary = "{"x" * 301}"', "longer than 300"),
        ('[display]\ndocs = "example.org"', "https://"),
        ('[display.picture]\nstyle = "blue"', "'style' must be one of"),
        ('[display.picture]\ngroup = "day/mean"', "'day/mean' is not a group"),
        ('[display.picture]\nstore = "other"', "no gridded store is called"),
        ('[display.picture]\ntime = "yesterday"', "is not a time"),
        ('[display.picture]\ntime = "2020-01-01"', "outside the time range"),
        ("[display.picture]\nview = [10, 0, 0, 5]", "lon min < lon max"),
        ('[display.picture]\nview = "europe"', "'view' is"),
        ("[display.picture]\nview = [0, 9, 0, 5]\ncentre = [0, 0]", "only for view"),
        ("[display.picture]\ncentre = [0, 100]", "'centre' needs"),
        ("[display.picture]\nrange = [5, 1]", "the smaller first"),
        ('[display.picture]\nvariable = ["a", "b", "c"]', "'variable' is one name"),
    ],
)
def test_mistakes_are_found(recipe, text, message):
    add(recipe, text)
    errors = check_recipe(recipe).errors
    assert any(message in error for error in errors), errors


def test_card_file_is_checked(recipe):
    from PIL import Image

    path = recipe / "card.webp"
    path.write_bytes(b"not a picture, but longer than thirty bytes")
    assert any("must be a WebP" in error for error in check_recipe(recipe).errors)
    for lossless in (False, True):
        Image.new("RGB", (400, 300)).save(path, lossless=lossless)
        assert card_size(path) == (400, 300)
    assert any("must be a WebP" in error for error in check_recipe(recipe).errors)
    Image.new("RGB", SIZE).save(path)
    assert check_recipe(recipe).errors == []


def test_store_of_the_picture():
    store = {"kind": "global", "realm": "atmos", "project": "p", "groups": []}
    runs = [
        {**store, "experiment": "a", "name": "x", "wp": 1},
        {**store, "experiment": "b", "name": "x", "wp": 1},
        {**store, "experiment": "b", "name": "x", "wp": 2},
    ]

    def pick(**picture):
        return picture_store({"store": runs, "display": {"picture": picture}})

    assert pick() is runs[0]
    assert pick(store="b/x") is runs[2]
    with pytest.raises(ValueError, match="say which one"):
        pick(store="x")


def test_style():
    assert style_for(None, "pr", "30min/mean").unit == "mm/h"
    assert style_for("rain", "pr", "ocean/day/mean").unit == "mm/day"
    assert style_for(None, "tas", "1hr/point").offset == -273.15
    assert style_for(None, "salinity", "day/mean").unit == ""


@pytest.mark.parametrize("name", STYLES)
def test_colours_can_be_used(name):
    from matplotlib.colors import LinearSegmentedColormap

    LinearSegmentedColormap.from_list(name, list(STYLES[name].colours))


LON, LAT = np.array([100.0, -80.0, 359.9, -0.2]), np.array([30.0, -20.0, 10.0, 10.0])


@pytest.mark.parametrize("west", [-180.0, 0.0])
@pytest.mark.parametrize("north_first", [True, False])
def test_regular_grid(west, north_first):
    lon = west + np.arange(0.5, 360)
    lat = np.arange(-89.5, 90)[:: -1 if north_first else 1]
    field = np.broadcast_to(lat[:, None] * 1000 + lon % 360, (180, 360))
    ds = xr.Dataset({"v": (("lat", "lon"), field)}, coords={"lat": lat, "lon": lon})
    values, cell = card._regular(ds, ["v"], LON, LAT)
    assert np.abs(values - ((LAT) * 1000 + LON % 360)).max() < 501
    assert cell == pytest.approx(111e3, rel=0.01)


def test_regular_grid_has_edges():
    ds = xr.Dataset(
        {"v": (("lat", "lon"), np.ones((10, 10)))},
        coords={"lat": np.arange(10.0), "lon": np.arange(10.0)},
    )
    values, _ = card._regular(
        ds, ["v"], np.array([5.0, 20, 359]), np.array([5.0, 5, 5])
    )
    assert np.isfinite(values).tolist() == [True, False, False]


def test_other_grid():
    lon, lat = np.meshgrid(np.arange(90, 110.0), np.arange(20, 40.0))
    grid = xr.Dataset(
        {
            "clat": ("cell", np.radians(lat.ravel()), {"units": "radian"}),
            "clon": ("cell", np.radians(lon.ravel()), {"units": "radian"}),
        }
    )
    ds = xr.Dataset({"v": ("cell", lat.ravel() * 1000 + lon.ravel())})
    values, _ = card._scattered(ds, grid, ["v"], LON[:2], LAT[:2])
    assert values[0] == 30100
    assert np.isnan(values[1])


def test_healpix_regional_and_global():
    cells = np.arange(12 * 4**5)
    lon, lat = nested.healpix_to_lonlat(cells, 5)
    ds = xr.Dataset({"v": ("cell", lat)}, coords={"cell": cells})
    values, _ = card._healpix(ds, ["v"], 5, LON, LAT)
    assert np.abs(values - LAT).max() < 2
    some = ds.isel(cell=lat > 0)
    values, _ = card._healpix(some, ["v"], 5, LON, LAT)
    assert np.isfinite(values).tolist() == [True, False, True, True]


def test_card_from_source(recipe, capsys):
    lon, lat = np.arange(0.5, 360), np.arange(-59.5, 60)
    times = np.array(["2019-09-01T12:00", "2019-09-01T12:30"], "datetime64[ns]")
    field = rain(*np.meshgrid(lon, lat)).astype("float32")
    xr.Dataset(
        {"pr": (("time", "lat", "lon"), np.stack([field * np.nan, field]))},
        coords={"time": times, "lat": lat, "lon": lon},
    ).to_netcdf(recipe / "source.nc")
    add(recipe, '[display.picture]\ntime = "2019-09-01T12:30"\ncentre = [100, 20]\n')
    assert card.main(arguments(recipe)) == 0
    assert "30min/mean pr at 2019-09-01T12:30" in capsys.readouterr().out
    assert check_recipe(recipe).errors == []
    pixels = picture(recipe)
    # the wet spot is warm, dry land and sea are dark, space is darker
    assert pixels[190, 400, 0] > 200
    assert pixels[5, 5].sum() < 80


def test_card_from_store(recipe, tmp_path):
    level = 5
    cells = np.arange(12 * 4**level)
    lon, lat = nested.healpix_to_lonlat(cells, level)
    time = np.array(["2019-09-01T12:00"], "datetime64[ns]")
    ds = xr.Dataset(
        {"pr": (("time", "cell"), rain(lon, lat)[None].astype("float32"))},
        coords={"time": time, "cell": cells},
    )
    ds.to_zarr(
        tmp_path / "hub" / PATH, group=f"30min/mean/level_{level:02d}", zarr_format=3
    )
    path = recipe / "recipe.toml"
    path.write_text(path.read_text().replace("finest_level = 10", "finest_level = 5"))
    add(recipe, "[display.picture]\nview = [70, 130, 10, 50]\n")
    assert card.main(arguments(recipe, root=str(tmp_path / "hub"))) == 0
    assert picture(recipe)[225, 400, 0] > 200


def test_clear_messages(recipe):
    add(recipe, '[display.picture]\nvariable = "rain"\ntime = "2019-09-01"\n')
    with pytest.raises(SystemExit, match="no source file"):
        card.main(arguments(recipe))
    xr.Dataset(
        {"pr": (("time", "lat", "lon"), np.zeros((1, 2, 2)))},
        coords={"time": np.array(["2019-09-01"], "datetime64[ns]"), "lat": [0.0, 1.0]}
        | {"lon": [0.0, 1.0]},
    ).to_netcdf(recipe / "source.nc")
    with pytest.raises(SystemExit, match="no variable 'rain'; there are: pr"):
        card.main(arguments(recipe))


def arguments(recipe, root=None):
    import argparse

    return argparse.Namespace(recipe=recipe, root=root, work=None, out=None)


def picture(recipe):
    from PIL import Image

    return np.asarray(Image.open(recipe / "card.webp")).astype(int)


def test_check_needs_no_plotting_library():
    code = (
        "import sys; from recipe_tools.cli import main; main(['check']);"
        "assert not {'numpy', 'matplotlib', 'xarray'} & set(sys.modules)"
    )
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True)
