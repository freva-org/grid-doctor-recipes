"""NUKLEUS CEU-3: regional CORDEX-style runs, about 3 km over Germany.

Source: ``<root>/<institute>/<driving>/<experiment>/<member>/<rcm>/<rcm version>/
<freq>/<var>/<version>/*.nc``, read in place, newest version only. The root is
``$NUKLEUS_ROOT`` or the NUKLEUS archive on Levante. One store per simulation
(institute, driving model, experiment).

Groups are ``<freq>/<method>``, the method from the last ``time:`` entry of the
cell_methods of a variable. Fixed fields (member ``r0i0p0`` for CLMcom) go to
``fx/point``. The time of a mean is the start of its interval (``time_bnds``).

The variables, their files and time ranges come from an index per simulation,
built once from the files and kept in ``$RECIPE_CACHE/index``.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import re
import threading
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import numpy as np
    import xarray as xr

logger = logging.getLogger(__name__)

ROOT = Path(os.environ.get("NUKLEUS_ROOT", "/work/bb1203/data_NUKLEUS_CMOR/CEU-3"))
FREQS = ("1hr", "3hr", "6hr", "day", "mon")
STEP = {"1hr": 1, "3hr": 3, "6hr": 6, "day": 24}  # hours; mon is one month
METHOD = {"point": "point", "mean": "mean", "maximum": "max", "minimum": "min"}
METHOD["sum"] = "sum"
FX_SKIP = {"areacella"}  # source-grid cell areas: meaningless on HEALPix
SOURCE_GRID = "CEU-3 rotated pole 0.0275 deg (385 x 345)"
CHUNK_CACHE = (
    256 * 2**20
)  # HDF5 chunk cache per variable: one source chunk (1hr: 116 MB)
MAX_OPEN = 400  # open source files per process
PAD = timedelta(days=2)  # file names do not always match the stamps (KIT 6hr)

# Years missing in the newest version but present in an older one are taken from
# the older version: (institute, driving, experiment, freq, var) -> older version.
FILL_FROM_OLDER = {
    (
        "CLMcom-KIT",
        "EC-Earth-Consortium-EC-Earth3-Veg",
        "historical",
        "day",
        "pvap",
    ): "v20221103",
    (
        "CLMcom-KIT",
        "EC-Earth-Consortium-EC-Earth3-Veg",
        "historical",
        "mon",
        "pvap",
    ): "v20221103",
}
_TIME_RANGE = re.compile(r"_(\d{4,12})-(\d{4,12})\.nc$")

try:  # netCDF-C and HDF5 are not thread-safe: share the runner's lock
    from recipe_runner.settings import NETCDF_LOCK as _LOCK
except ImportError:  # pragma: no cover
    _LOCK = threading.RLock()


# --- index -------------------------------------------------------------------
def _stamp(text: str, end: bool) -> Any:
    """Return a file-name date (YYYY[MM[DD[HH[MM]]]]); *end*: last moment it covers."""
    import pandas as pd

    fmt = {4: "%Y", 6: "%Y%m", 8: "%Y%m%d", 10: "%Y%m%d%H", 12: "%Y%m%d%H%M"}[len(text)]
    t = pd.Timestamp(pd.to_datetime(text, format=fmt))
    if end:
        step = {
            4: pd.DateOffset(years=1),
            6: pd.DateOffset(months=1),
            8: pd.Timedelta(days=1),
        }.get(len(text))
        t = t + step - pd.Timedelta(seconds=1) if step is not None else t
    return t


def method_of(cell_methods: str) -> str | None:
    """Return the group method from CF cell_methods: the last ``time:`` entry.

    'time: maximum within days time: mean over days' gives mean.
    """
    found = re.findall(r"time:\s*(\w+)", cell_methods or "")
    return METHOD.get(found[-1]) if found else "point"


def _readable(files: list[Path]) -> Path:
    """Return the first file of *files* that opens (2 files fail with an HDF error)."""
    import xarray as xr

    for f in files:
        try:
            with xr.open_dataset(f, decode_times=False):
                return f
        except Exception:  # noqa: BLE001
            logger.warning("cannot open %s: skipped", f)
    raise OSError(f"no readable file in {files[0].parent}")


def _var_info(var_dir: str) -> dict[str, Any] | None:
    """Return the newest version of one variable: files, time range, method, attrs."""
    import pandas as pd
    import xarray as xr

    path = Path(var_dir)
    versions = sorted(p for p in path.iterdir() if p.is_dir() and any(p.glob("*.nc")))
    if not versions:  # an empty version dir
        return None
    files = sorted(versions[-1].glob("*.nc"))  # skips hidden partial files
    info: dict[str, Any] = {
        "version": versions[-1].name,
        "n_versions": len(versions),
        "files": [],
    }
    with xr.open_dataset(_readable(files), decode_times=False) as ds:
        var = ds[path.name]
        info["cell_methods"] = var.attrs.get("cell_methods", "")
        keep = ("standard_name", "long_name", "units", "cell_methods")
        info["attrs"] = {k: str(v) for k, v in var.attrs.items() if k in keep}
        info["dims"] = list(var.dims)
        info["calendar"] = ds["time"].attrs.get("calendar", "") if "time" in ds else ""
        info["global"] = {k: str(v)[:2000] for k, v in ds.attrs.items()}
    p = path.parts
    older = FILL_FROM_OLDER.get((p[-8], p[-7], p[-6], p[-2], p[-1]))
    if older:  # files of the older version for years the newest lacks
        years = {m[1][:4] for f in files if (m := _TIME_RANGE.search(f.name))}
        extra = [
            f
            for f in sorted((path / older).glob("*.nc"))
            if (m := _TIME_RANGE.search(f.name)) and m[1][:4] not in years
        ]
        info["filled_from"] = {older: [f.name for f in extra]}
        files = sorted(files + extra, key=lambda f: f.name)
    for f in files:
        m = _TIME_RANGE.search(f.name)
        if m is None:
            info["files"].append([str(f), None, None])
        else:
            start, end = str(_stamp(m[1], False)), str(_stamp(m[2], True))
            info["files"].append([str(f), start, end])
    if "time" in info["dims"]:  # first and last stored time (interval start for means)
        method = method_of(info["cell_methods"])
        for pos, f in ((0, _readable(files)), (-1, _readable(files[::-1]))):
            with xr.open_dataset(f, use_cftime=False) as ds:
                if method != "point" and "time_bnds" in ds:
                    t = ds["time_bnds"].values[pos, 0]
                else:
                    t = ds["time"].values[pos]
                info["first" if pos == 0 else "last"] = str(pd.Timestamp(t))
    return info


def build_index(sim: tuple[str, str, str], workers: int = 16) -> dict[str, Any]:
    """Return the variables per frequency (newest versions) of one simulation."""
    inst, drv, exp = sim
    base = ROOT / inst / drv / exp
    var_dirs = sorted(
        str(v)
        for v in base.glob("*/*/*/*/*")
        if v.is_dir() and v.parent.name in (*FREQS, "fx")
    )
    with ProcessPoolExecutor(workers) as pool:
        infos = list(pool.map(_var_info, var_dirs))
    index: dict[str, Any] = {"simulation": list(sim), "freq": {}}
    for var_dir, info in zip(var_dirs, infos, strict=True):
        if info is None:
            continue
        p = Path(var_dir)
        info.update(member=p.parts[-5], rcm=p.parts[-4], rcm_version=p.parts[-3])
        index["freq"].setdefault(p.parts[-2], {})[p.name] = info
    return index


@functools.cache
def index(sim: tuple[str, str, str]) -> dict[str, Any]:
    """Return the index of *sim*, built on first use and kept in the cache."""
    folder = os.environ.get("RECIPE_CACHE")
    if not folder:
        raise RuntimeError("RECIPE_CACHE is not set (the runner sets it)")
    path = Path(folder) / "index" / f"{'_'.join(sim)}.json"
    if not path.exists():
        logger.info("building the index of %s (once)", "_".join(sim))
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}")
        tmp.write_text(json.dumps(build_index(sim)))
        tmp.rename(path)
    data: dict[str, Any] = json.loads(path.read_text())
    return data


@functools.cache
def excluded(sim: tuple[str, str, str]) -> frozenset[tuple[str, str]]:
    """Return (freq, var) whose time axis is implausible.

    A time axis is implausible when it ends more than a year after the median end
    of the variables of the simulation at that frequency. Found: GERICS MIROC6
    ssp370-GWL2K day, 45 pressure-level variables with hourly-sized files
    labelled daily (axis to 2157-2182). Left out and logged.
    """
    import pandas as pd

    out = set()
    for freq, vars_ in index(sim)["freq"].items():
        lasts = {v: pd.Timestamp(i["last"]) for v, i in vars_.items() if i.get("last")}
        if not lasts:
            continue
        median = pd.Series(list(lasts.values())).median()
        for var, last in lasts.items():
            if last > median + pd.Timedelta(days=366):
                out.add((freq, var))
    if out:
        logger.warning(
            "%s: %d variables left out (time axis too long): %s",
            "_".join(sim),
            len(out),
            ", ".join(f"{f}/{v}" for f, v in sorted(out)[:10]),
        )
    return frozenset(out)


def _sim(store: dict[str, Any]) -> tuple[str, str, str]:
    facets = store["facets"]
    return facets["institute"], facets["driving_model"], facets["experiment"]


def _vars(sim: tuple[str, str, str], group: str) -> dict[str, dict[str, Any]]:
    """Return the variables of *group*: {name: info}."""
    freq, method = group.split("/")
    out = {}
    for var, info in index(sim)["freq"].get(freq, {}).items():
        if (freq, var) in excluded(sim):
            continue
        if "time" in info["dims"] and method_of(info["cell_methods"]) == method:
            out[var] = info
    return out


# --- recipe functions --------------------------------------------------------
def _last(group: str, end: datetime) -> datetime:
    """Return the last time step before *end* (the runner passes last + one step)."""
    freq = group.split("/")[0]
    if freq == "mon":
        year, month = (end.year, end.month - 1) if end.month > 1 else (end.year - 1, 12)
        return end.replace(year=year, month=month)
    return end - timedelta(hours=STEP[freq])


def files(
    group: str, start: datetime, end: datetime, store: dict[str, Any]
) -> list[str]:
    """Return the files of the variables of *group* that overlap the window.

    The fixed fields come with the first task of each group (written once).
    """
    import pandas as pd

    sim = _sim(store)
    t0, t1 = pd.Timestamp(start), pd.Timestamp(_last(group, end))
    out = []
    for info in _vars(sim, group).values():
        for path, first, last in info["files"]:
            if first is None or (
                pd.Timestamp(first) - PAD <= t1 and pd.Timestamp(last) + PAD >= t0
            ):
                out.append(path)
    if t0 == pd.Timestamp(store["run"]["time"][group][0]):
        for var, info in index(sim)["freq"].get("fx", {}).items():
            if var not in FX_SKIP:
                out += [p for p, _, _ in info["files"]]
    return out


def _decode(values: Any, units: str, calendar: str) -> np.ndarray:
    import numpy as np
    import xarray as xr

    times = xr.coding.times.decode_cf_datetime(
        np.asarray(values), units, calendar, use_cftime=False
    )
    return np.asarray(times, dtype="datetime64[ns]")


class _Source:
    """One open source file of one variable: decoded time axis, chunk cache.

    The files are zlib-compressed in chunks of many time steps (1hr: 219). With a
    cache of one chunk, consecutive tasks decompress each chunk once.
    """

    def __init__(self, path: str, var: str) -> None:
        import netCDF4

        self.nc = netCDF4.Dataset(path)
        self.var = self.nc.variables[var]
        self.var.set_auto_maskandscale(True)
        try:
            self.var.set_var_chunk_cache(size=CHUNK_CACHE, nelems=1009, preemption=0.75)
        except Exception:  # noqa: BLE001, S110  (contiguous variables have no cache)
            pass
        self.dims = list(self.var.dimensions)
        self.time: np.ndarray | None = None
        self.start: np.ndarray | None = None
        if "time" in self.dims:
            t = self.nc.variables["time"]
            units, calendar = t.units, getattr(t, "calendar", "standard")
            self.time = _decode(t[:], units, calendar)
            bounds = getattr(t, "bounds", "time_bnds")
            if bounds in self.nc.variables:
                self.start = _decode(self.nc.variables[bounds][:, 0], units, calendar)

    def heights(self) -> dict[str, str]:
        """Return size-1 height dimensions (e.g. height_100m) as {dim: "100 m"}."""
        out = {}
        for i, d in enumerate(self.dims):
            if d.startswith("height") and self.var.shape[i] == 1:
                if d in self.nc.variables:
                    v = self.nc.variables[d]
                    out[d] = f"{float(v[:][0]):g} {getattr(v, 'units', 'm')}"
                else:
                    out[d] = d.removeprefix("height_")
        return out

    def scalar_height(self) -> str | None:
        """Return a scalar height coordinate (CF ``coordinates``, tas: "2 m")."""
        for c in getattr(self.var, "coordinates", "").split():
            v = self.nc.variables.get(c)
            if c.startswith("height") and v is not None and v.ndim == 0:
                return f"{float(v[...]):g} {getattr(v, 'units', 'm')}"
        return None


_sources: dict[tuple[str, str], _Source] = {}


def _source(path: str, var: str) -> _Source:
    key = (path, var)
    if key not in _sources:
        # one open file per variable: tasks move forward in time, so the
        # previous file of the variable is done
        for old_key in [k for k in _sources if k[1] == var]:
            _sources.pop(old_key).nc.close()
        if len(_sources) >= MAX_OPEN:
            _sources.pop(next(iter(_sources))).nc.close()
        _sources[key] = _Source(path, var)
    return _sources[key]


@functools.cache
def _grid(path: str) -> xr.Dataset:
    """Return the source grid coordinates (rlat, rlon, lat, lon), once per process."""
    import xarray as xr

    with xr.open_dataset(path) as ds:
        # reset_coords: drop scalar coords such as height 2 m
        return xr.Dataset(
            coords={
                c: ds[c].reset_coords(drop=True).load()
                for c in ("rlat", "rlon", "lat", "lon")
                if c in ds
            }
        )


def _attrs(
    info: dict[str, Any], var: str, heights: dict[str, str], scalar: Any
) -> dict[str, Any]:
    keep = ("standard_name", "long_name", "units")
    attrs = {k: v for k, v in info.get("attrs", {}).items() if k in keep}
    attrs.update(original_name=var, source_grid=SOURCE_GRID)
    if heights or scalar:
        attrs["height"] = next(iter(heights.values())) if heights else scalar
    return attrs


def open_files(
    paths: list[str], group: str, times: np.ndarray, store: dict[str, Any]
) -> xr.Dataset:
    """Return the variables of *paths* at *times* (fixed fields: all), in memory."""
    import numpy as np
    import xarray as xr

    sim = _sim(store)
    freq, method = group.split("/")
    times = np.asarray(times, dtype="datetime64[ns]")
    by_var: dict[str, list[Path]] = {}
    for p in map(Path, paths):
        by_var.setdefault(p.parts[-3], []).append(p)
    grid = None
    fields = []
    for var, var_files in by_var.items():
        kind = "fx" if "/fx/" in str(var_files[0]) else freq
        info = index(sim)["freq"].get(kind, {}).get(var, {})
        stamps, pieces = [], []
        dims: list[str] = []
        heights: dict[str, str] = {}
        scalar = None
        with _LOCK:
            if grid is None:
                grid = _grid(str(var_files[0]))
            for f in sorted(var_files):
                try:
                    src = _source(str(f), var)
                except Exception as error:  # noqa: BLE001  (2 files: HDF error)
                    logger.warning("cannot open %s (%s): its steps stay NaN", f, error)
                    continue
                dims, heights, scalar = src.dims, src.heights(), src.scalar_height()
                if src.time is None:  # fixed field
                    pieces.append(np.ma.filled(src.var[:].astype(np.float32), np.nan))
                    continue
                use_start = method != "point" and src.start is not None
                axis = src.start if use_start else src.time
                assert axis is not None
                sel = np.flatnonzero((axis >= times[0]) & (axis <= times[-1]))
                if not sel.size:
                    continue
                i0, i1 = int(sel[0]), int(sel[-1]) + 1
                pieces.append(np.ma.filled(src.var[i0:i1].astype(np.float32), np.nan))
                stamps.append(axis[i0:i1])
        if not pieces:
            continue
        data = pieces[0] if len(pieces) == 1 else np.concatenate(pieces, axis=0)
        if len(stamps) > 1:  # overlapping files (KIT 6hr 1981-83): first of each stamp
            all_stamps = np.concatenate(stamps)
            _, first = np.unique(all_stamps, return_index=True)
            if first.size < all_stamps.size:
                first.sort()
                data, stamps = data[first], [all_stamps[first]]
        squeeze = tuple(i for i, d in enumerate(dims) if d in heights)
        data = np.squeeze(data, axis=squeeze) if squeeze else data
        out_dims = [d for d in dims if d not in heights]
        coords: dict[str, Any] = {d: grid[d] for d in out_dims if d in grid}
        if stamps:
            coords["time"] = np.concatenate(stamps)
        fields.append(
            xr.DataArray(
                data,
                dims=out_dims,
                coords=coords,
                attrs=_attrs(info, var, heights, scalar),
                name=var,
            )
        )
    if times.size and fields and any("time" in f.dims for f in fields):
        # variables with no file in this window (archive gaps): all NaN, so that
        # every task holds every variable of the group
        present = {f.name for f in fields}
        for var, info in _vars(sim, group).items():
            if var in present or not info.get("files"):
                continue
            with _LOCK:
                src = _source(info["files"][0][0], var)
                dims, heights = src.dims, src.heights()
                scalar, shape = src.scalar_height(), src.var.shape
            out_dims = [d for d in dims if d not in heights]
            size = [
                len(times) if d == "time" else n
                for d, n in zip(dims, shape, strict=True)
                if d not in heights
            ]
            coords = {d: grid[d] for d in out_dims if grid is not None and d in grid}
            coords["time"] = times
            logger.warning(
                "%s %s: no source of %s for %s .. %s: NaN",
                "_".join(sim),
                group,
                var,
                times[0],
                times[-1],
            )
            fields.append(
                xr.DataArray(
                    np.full(size, np.nan, np.float32),
                    dims=out_dims,
                    coords=coords,
                    attrs=_attrs(info, var, heights, scalar),
                    name=var,
                )
            )
    out = xr.merge(
        fields, join="outer", compat="override", combine_attrs="drop_conflicts"
    )
    out.attrs = {}
    for f in fields:  # merge keeps variable attributes only where they agree
        out[f.name].attrs = f.attrs
    if grid is None:
        return out
    return out.assign_coords({c: grid[c] for c in ("lat", "lon") if c in grid})


def grid(group: str, sample: xr.Dataset, fetch: Callable[[str], str]) -> xr.Dataset:
    """Return the grid for the weights: one time-dependent field, one step."""
    name = next(n for n, v in sample.data_vars.items() if "time" in v.dims)
    return sample[[name]].isel(time=0)
