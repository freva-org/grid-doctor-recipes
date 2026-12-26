"""``recipes card``: draw the picture of a dataset for the website.

    recipes card recipes/cmorph-cdr --work DIR      # from the source files
    recipes card recipes/cmorph-cdr --from https://s3.waterpark.dkrz.de

The first uses the recipe's own ``files`` and ``open_files``, so it also shows
whether they work. The second reads the converted store below a root (an
address or a folder). What to draw is in ``[display.picture]``; what is not
given there is chosen here. The result is ``card.webp`` in the recipe folder.
"""

from __future__ import annotations

import argparse
import logging
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from recipe_tools.display import (
    CARD,
    SIZE,
    Style,
    picture_group,
    picture_store,
    style_for,
)
from recipe_tools.recipe import run_options, store_path

if TYPE_CHECKING:
    import numpy as np
    import xarray as xr

logger = logging.getLogger("recipe_runner")

SHARPER = 2  # drawn this much larger, then scaled down
NIGHT, SEA, LAND, COAST = "#0a1826", "#10273b", "#2b4357", "#ffffff"
EARTH = 6371000.0  # m
BLOCK = 65536  # cells of a store are read in blocks of a chunk

# Values at points given by lon and lat (degrees, NaN outside the earth), and
# the width of a grid cell in metres.
Field = tuple["np.ndarray", float]


@dataclass(frozen=True)
class View:
    """The part of the earth on the picture: a globe, or *half* metres each way."""

    lon: float
    lat: float
    half: float | None = None

    @classmethod
    def of(cls, picture: Mapping[str, Any], bbox: list[float]) -> View:
        """Return the view as asked for, else one that fits the data."""
        view = picture.get("view")
        if view is None:
            wide = bbox[1] - bbox[0] > 180 or bbox[3] - bbox[2] > 90
            view = "globe" if wide or "centre" in picture else bbox
        if view == "globe":
            lon, lat = picture.get("centre", (0.0, 20.0))
            return cls(float(lon), float(lat))
        import math

        west, east, south, north = map(float, view)
        lat = (south + north) / 2
        degree = math.pi * EARTH / 180
        tall = (north - south) * degree / 2
        wide_m = (east - west) * degree * math.cos(math.radians(lat)) / 2
        return cls((west + east) / 2, lat, max(tall, wide_m * SIZE[1] / SIZE[0]))


def _pixels(view: View) -> tuple[Any, list[float], np.ndarray, np.ndarray]:
    """Return the projection, its extent, and lon and lat of every pixel."""
    import cartopy.crs as ccrs
    import numpy as np

    width, height = (n * SHARPER for n in SIZE)
    if view.half is None:
        projection: Any = ccrs.Orthographic(view.lon, view.lat)
        half = 6378137.0 * 1.06
    else:
        projection = ccrs.LambertAzimuthalEqualArea(view.lon, view.lat)
        half = view.half
    wide = half * width / height
    grid = np.meshgrid(
        np.linspace(-wide, wide, width), np.linspace(half, -half, height)
    )
    points = ccrs.PlateCarree().transform_points(projection, *grid)
    lons, lats = points[..., 0].copy(), points[..., 1].copy()
    lons[~np.isfinite(lats)] = np.nan
    lats[~np.isfinite(lons)] = np.nan
    return projection, [-wide, wide, -half, half], lons, lats


# --- the data ----------------------------------------------------------------


def _names(ds: xr.Dataset, asked: str | list[str] | None) -> list[str]:
    """Return the variables to draw; without *asked* the first that is a map."""
    if asked:
        names = [asked] if isinstance(asked, str) else list(asked)
        for name in names:
            if name not in ds.data_vars:
                known = ", ".join(map(str, ds.data_vars))
                raise SystemExit(f"no variable '{name}'; there are: {known}")
        return names
    horizontal = {"cell", "lat", "lon", "rlat", "rlon", "y", "x", "ncells"}
    for key, var in ds.data_vars.items():
        dims = {str(d) for d in var.dims}
        if "time" in dims and dims <= horizontal | {"time"}:
            return [str(key)]
    raise SystemExit("cannot choose a variable: set 'variable' in [display.picture]")


def _step(ds: xr.Dataset, time: str | None) -> tuple[xr.Dataset, str]:
    """Return the step nearest to *time* (default: the middle one)."""
    import numpy as np

    times = ds["time"].values
    where = len(times) // 2
    if time is not None:
        where = int(np.abs(times - np.datetime64(time)).argmin())
        near = abs(times[where] - np.datetime64(time))
        if near > np.timedelta64(31, "D"):
            raise SystemExit(f"no data near {time}; nearest is {times[where]}")
    return ds.isel(time=where), str(np.datetime_as_string(times[where], "m"))


def _flat(var: xr.DataArray, dims: set[str]) -> xr.DataArray:
    extra = [str(d) for d in var.dims if str(d) not in dims]
    if extra:
        raise SystemExit(
            f"'{var.name}' also has the dimension {', '.join(extra)}: "
            "choose a variable that is a map"
        )
    return var


def _speed(parts: list[np.ndarray]) -> np.ndarray:
    import numpy as np

    return cast("np.ndarray", np.hypot(*parts)) if len(parts) == 2 else parts[0]


def _regular(
    ds: xr.Dataset, names: list[str], lon: np.ndarray, lat: np.ndarray
) -> Field:
    """Nearest cell on a grid with one-dimensional ``lat`` and ``lon``."""
    import numpy as np

    where, inside = {}, np.ones(lon.shape, bool)
    for axis, wanted in (("lat", lat), ("lon", lon)):
        have = ds[axis].values.astype(float)
        if axis == "lon":
            have = have % 360
            wanted = wanted % 360
        order = np.argsort(have)
        have = have[order]
        step = float(np.median(np.diff(have)))
        if axis == "lon":  # across the seam
            order = np.concatenate([order[-1:], order, order[:1]])
            have = np.concatenate([have[-1:] - 360, have, have[:1] + 360])
        right = np.searchsorted(have, wanted).clip(1, have.size - 1)
        near = right - (wanted - have[right - 1] < have[right] - wanted)
        inside &= np.abs(have[near] - wanted) <= 0.75 * step
        where[axis] = order[near]
    parts = []
    for name in names:
        var = _flat(ds[name], {"lat", "lon"}).transpose("lat", "lon")
        parts.append(var.values[where["lat"], where["lon"]].astype(float))
    values = np.where(inside, _speed(parts), np.nan)
    return values, float(np.radians(step) * EARTH)


def _scattered(
    ds: xr.Dataset, grid: xr.Dataset, names: list[str], lon: np.ndarray, lat: np.ndarray
) -> Field:
    """Nearest cell centre on any other grid (rotated, curvilinear, triangles)."""
    import numpy as np
    from scipy.spatial import cKDTree

    def centre(*known: str) -> xr.DataArray:
        for source in (grid, ds):
            for name in known:
                if name in source.variables:
                    found: xr.DataArray = source[name]
                    return found
        raise SystemExit(f"the grid has no {known[0]}")

    lats, lons = centre("lat", "clat", "latitude"), centre("lon", "clon", "longitude")

    def radians(var: xr.DataArray) -> np.ndarray:
        values = var.values.astype(float).ravel()
        in_degrees = "rad" not in str(var.attrs.get("units", "degree"))
        return np.radians(values) if in_degrees else values

    def unit(lam: np.ndarray, phi: np.ndarray) -> np.ndarray:
        return np.stack(
            [np.cos(phi) * np.cos(lam), np.cos(phi) * np.sin(lam), np.sin(phi)], -1
        )

    centres = unit(radians(lons), radians(lats))
    tree = cKDTree(centres)
    few = centres[:: max(1, len(centres) // 1000)]
    spacing = float(np.median(tree.query(few, k=2)[0][:, 1]))
    far, near = tree.query(unit(np.radians(lon), np.radians(lat)))
    dims = {str(d) for d in lats.dims}
    parts = []
    for name in names:
        var = ds[name]
        if set(map(str, var.dims)) != dims and var.size == lats.size:
            parts.append(var.values.ravel()[near].astype(float))
        else:
            var = _flat(var, dims).transpose(*lats.dims)
            parts.append(var.values.ravel()[near].astype(float))
    values = np.where(far <= 1.5 * spacing, _speed(parts), np.nan)
    return values, spacing * EARTH


def _healpix(
    ds: xr.Dataset, names: list[str], level: int, lon: np.ndarray, lat: np.ndarray
) -> Field:
    """Cells of a converted store; only the blocks in view are read."""
    import numpy as np
    from healpix_geo import nested

    cells = nested.lonlat_to_healpix(lon, lat, level).astype("int64")
    wanted, back = np.unique(cells, return_inverse=True)
    there = np.ones(wanted.size, bool)
    positions = wanted
    if ds.sizes["cell"] != 12 * 4**level:  # regional: some cells, listed in "cell"
        have = ds["cell"].values.astype("int64")
        positions = np.searchsorted(have, wanted).clip(max=have.size - 1)
        there = have[positions] == wanted

    def read(name: str) -> np.ndarray:
        var = _flat(ds[name], {"cell"})
        out = np.full(wanted.size, np.nan)
        for block in np.unique(positions[there] // BLOCK):
            here = there & (positions // BLOCK == block)
            part = var.isel(cell=slice(block * BLOCK, (block + 1) * BLOCK)).values
            out[here] = part[positions[here] - block * BLOCK]
        return out

    values = _speed([read(name) for name in names])[back].reshape(lon.shape)
    return values, float(EARTH * np.sqrt(4 * np.pi / (12 * 4**level)))


def from_store(
    root: str, path: str, group: str, level: int, view: View
) -> tuple[xr.Dataset, int]:
    """Open the level of a converted store that is about as fine as the picture."""
    import numpy as np
    import xarray as xr

    half = view.half or 6378137.0
    pixel = 2 * half / SIZE[1]
    fits = int(np.ceil(np.log2(np.sqrt(np.pi / 3) * EARTH / pixel)))
    level = max(0, min(level, fits))
    ds = xr.open_dataset(
        f"{root.rstrip('/')}/{path}",
        engine="zarr",
        group=f"{group}/level_{level:02d}",
        chunks=None,
        create_default_indexes=False,
    )
    return ds, level


def from_source(
    folder: Path, path: str, group: str, time: str | None, work: Path
) -> tuple[xr.Dataset, xr.Dataset | None]:
    """Open one step with the recipe's functions; also the grid if not regular."""
    import numpy as np

    from .pipeline import fetch_files
    from .store import Store

    store = Store(folder, path, work, time)
    axis = store.times(store.groups[group])
    where = len(axis) // 2
    if time is not None:
        where = int(np.abs(axis - np.datetime64(time)).argmin())
    times = axis[where : where + 1]
    files = store.files(store.groups[group], times)
    paths = fetch_files(store, files)
    if not paths:
        wanted = ", ".join(f.url for f in files) or "nothing"
        raise SystemExit(f"no source file for {times[0]}: files() returned {wanted}")
    ds = store.open(store.groups[group], paths, times)
    if ds.get("lat") is not None and ds["lat"].ndim == ds["lon"].ndim == 1:
        if ds["lat"].dims == ("lat",) and ds["lon"].dims == ("lon",):
            return ds, None
    return ds, store.grid(store.groups[group], ds)


# --- the picture -------------------------------------------------------------


def _smooth(values: np.ndarray, wide: float) -> np.ndarray:
    """Blur the edges of cells that are *wide* pixels wide; gaps stay gaps."""
    import numpy as np
    from scipy.ndimage import gaussian_filter

    if wide < 3:
        return values
    valid = np.isfinite(values)
    weight = gaussian_filter(valid.astype(float), 0.5 * wide)
    total = gaussian_filter(np.where(valid, values, 0.0), 0.5 * wide)
    out: np.ndarray = np.where(valid, total / np.maximum(weight, 1e-6), np.nan)
    return out


def draw(
    values: np.ndarray,
    earth: np.ndarray,
    style: Style,
    limits: tuple[float, float],
    projection: Any,
    extent: list[float],
    globe: bool,
    target: Path,
) -> None:
    """Write the picture; *earth* says which pixels are not space.

    Without a network it has no coastlines.
    """
    import cartopy.feature as cfeature
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.patheffects as effects
    import matplotlib.pyplot as plt
    import numpy as np
    from matplotlib.colors import LinearSegmentedColormap, ListedColormap, PowerNorm
    from PIL import Image

    width, height = SIZE
    cmap = LinearSegmentedColormap.from_list("card", list(style.colours))
    sea = np.where(earth, 1.0, np.nan)

    def paint(coast: bool) -> Any:
        figure = plt.figure(
            figsize=(width / 100, height / 100), dpi=100 * SHARPER, facecolor=NIGHT
        )
        ax: Any = figure.add_axes((0, 0, 1, 1), projection=projection, facecolor=NIGHT)
        ax.set_xlim(extent[:2])
        ax.set_ylim(extent[2:])
        ax.spines["geo"].set_visible(False)
        ax.imshow(sea, extent=extent, cmap=ListedColormap([SEA]), zorder=0)
        ax.imshow(
            np.ma.masked_invalid(values),
            extent=extent,
            cmap=cmap,
            norm=PowerNorm(style.gamma, *limits),
            zorder=2,
            interpolation="nearest",
        )
        if coast:
            detail = "110m" if globe else "50m"
            ax.add_feature(cfeature.LAND.with_scale(detail), facecolor=LAND, zorder=1)
            # A dark edge keeps the white line visible on pale colours.
            wide = 0.6 if globe else 0.75
            edge = effects.Stroke(linewidth=2.2 * wide, foreground=NIGHT, alpha=0.75)
            line = {
                "edgecolor": COAST,
                "zorder": 3,
                "linewidth": wide,
                "path_effects": [edge, effects.Normal()],
            }
            ax.add_feature(cfeature.COASTLINE.with_scale(detail), **line)
            if extent[3] < 500_000:
                ax.add_feature(cfeature.BORDERS.with_scale("50m"), **line)
        figure.canvas.draw()
        return figure

    try:
        figure = paint(coast=True)
    except OSError as error:  # the map data is downloaded on first use
        logger.warning("no coastlines, cannot download them: %s", error)
        plt.close("all")
        figure = paint(coast=False)
    image = Image.fromarray(np.asarray(figure.canvas.buffer_rgba())).convert("RGB")
    plt.close(figure)
    image.resize(SIZE, Image.Resampling.LANCZOS).save(target, quality=82, method=6)


def _read(folder: Path) -> dict[str, Any]:
    from .store import read_recipe

    return read_recipe(folder)


def card(folder: Path, root: str | None, work: Path, target: Path) -> None:
    """Draw the card of the recipe in *folder*."""
    import numpy as np

    data = _read(folder)
    picture = data.get("display", {}).get("picture", {})
    store = picture_store(data)
    group = picture_group(data, store)
    path, time = store_path(store), picture.get("time")
    view = View.of(picture, store["facets"]["bbox"])
    projection, extent, lons, lats = _pixels(view)
    seen = np.isfinite(lons)
    lon, lat = lons[seen], lats[seen]

    sample: Callable[[xr.Dataset, list[str]], Field]
    if root:
        levels = run_options(data, store).get("levels", {})
        finest = int(levels.get(group, store["finest_level"]))
        ds, level = from_store(root, path, group, finest, view)

        def sample(step: xr.Dataset, names: list[str]) -> Field:
            return _healpix(step, names, level, lon, lat)

    else:
        if time is None and group not in run_options(data, store).get("time", {}):
            raise SystemExit("set 'time' in [display.picture]: there is no [run.time]")
        ds, grid = from_source(folder, path, group, time, work)

        def sample(step: xr.Dataset, names: list[str]) -> Field:
            if grid is None:
                return _regular(step, names, lon, lat)
            return _scattered(step, grid, names, lon, lat)

    names = _names(ds, picture.get("variable"))
    step, shown = _step(ds, time)
    style = style_for(picture.get("style"), names[0], group)
    found, cell = sample(step, names)
    values = np.full(lons.shape, np.nan)
    values[seen] = found * style.scale + style.offset
    filled = np.isfinite(values[seen]).mean()
    if not filled:
        raise SystemExit(f"{names[0]} at {shown}: only missing values in this view")
    low, high = (float(v) for v in np.nanpercentile(values, [1, 99]))
    limits = picture.get("range") or style.limits
    if limits is None:
        limits = (low, high) if low < high else (low, low + 1)
    print(
        f"{path}\n  {group} {'/'.join(names)} at {shown}, {100 * filled:.0f} % of the "
        f"view has data\n  values {low:.4g} to {high:.4g} {style.unit}, "
        f"colours {limits[0]:.4g} to {limits[1]:.4g}"
    )
    if high < limits[0] or low > limits[1]:
        logger.warning("all values are outside the colours: wrong unit, or set 'range'")
    pixel = (extent[3] - extent[2]) / values.shape[0]
    values = _smooth(values, cell / pixel)
    limits = (float(limits[0]), float(limits[1]))
    draw(values, seen, style, limits, projection, extent, view.half is None, target)
    print(f"  {target}")


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the arguments of ``recipes card``."""
    parser.add_argument("recipe", type=Path, help="recipe folder or name")
    parser.add_argument(
        "--from",
        dest="root",
        help="read the converted store below this address or folder, not the source",
    )
    parser.add_argument(
        "--work", type=Path, help="folder for downloads ($WATERPARK_WORK)"
    )
    parser.add_argument(
        "--out", type=Path, help=f"default: {CARD} in the recipe folder"
    )


def main(args: argparse.Namespace) -> int:
    """Run ``recipes card``."""
    import os

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    folder = args.recipe if args.recipe.is_dir() else Path("recipes") / args.recipe
    if not (folder / "recipe.toml").is_file():
        raise SystemExit(f"no recipe {folder}")
    work = args.work or os.environ.get("WATERPARK_WORK")
    with tempfile.TemporaryDirectory() as scratch:
        try:
            card(folder, args.root, Path(work or scratch), args.out or folder / CARD)
        except (KeyError, ValueError) as error:
            raise SystemExit(f"{folder.name}: {error}") from error
    return 0
