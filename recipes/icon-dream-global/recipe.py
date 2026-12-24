"""ICON-DREAM-Global v1, the global reanalysis of DWD.

GRIB2 on the ICON R03B07 grid (grid 26, 2,949,120 cells, about 13 km), level 9.
One file per variable and month from DWD opendata, read with cfgrib (needs
eccodes).

- ``1hr/point``: 2D fields, and 3D fields on the 10 lowest model levels.
- ``1hr/mean``: pr, rsds, rsdsdir, rsdsdif, evspsbl.
- ``day/max``, ``day/min``: calendar-day extremes from the hourly files.
- ``fx/point``: orog and sftlf, plus the heights zg and zghalf of the model
  levels (from HHL), read with ``1hr/point``.

The hourly files hold 3-hourly cycles with steps 1-3 h. Valid times run from
21-24 UTC of the last day of the previous month to 00:00 of the next month, so
each file is clipped to its own month. Means and sums are stamped at the start
of the hour.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

if TYPE_CHECKING:
    import xarray as xr

BASE = "https://opendata.dwd.de/climate_environment/REA/ICON-DREAM-Global"
GRID_URL = f"{BASE}/invariant/ICON-DREAM-Global_grid.nc"
CONSTANT_FILE = "invariant/ICON-DREAM-Global_constant_fields.grb"
GRID_UUID = "a27b8de618c411e4820ab5b098c6a5c0"  # uuidOfHGrid of GRIB and grid file
SOURCE_GRID = "icon_R03B07_grid26"
CELLS = 2949120


class Var(NamedTuple):
    """Output variable: name, factor on the source, units, standard_name, long_name."""

    name: str
    factor: float
    units: str
    standard_name: str | None
    long_name: str


class Src(NamedTuple):
    """One DWD variable: how to decode it, its GRIB units, the output variable."""

    decode: str  # instant, accum_1h, avg_since_start, cycle_max, cycle_min
    units: str  # GRIB units with "**" removed (checked when opening)
    out: Var


def _inst(units: str, out: Var) -> Src:
    return Src("instant", units, out)


# 1hr/point, 2D. QV_S is the specific humidity at the ground (typeOfLevel
# surface), not at 2 m: hussfc, not huss.
POINT_2D = {
    "T_2M": _inst(
        "K",
        Var("tas", 1.0, "K", "air_temperature", "Near-surface (2 m) air temperature"),
    ),
    "TD_2M": _inst(
        "K",
        Var("tdps", 1.0, "K", "dew_point_temperature", "2 m dew point temperature"),
    ),
    "PS": _inst(
        "Pa", Var("ps", 1.0, "Pa", "surface_air_pressure", "Surface air pressure")
    ),
    "PMSL": _inst(
        "Pa",
        Var("psl", 1.0, "Pa", "air_pressure_at_mean_sea_level", "Sea level pressure"),
    ),
    "CLCT": _inst(
        "%", Var("clt", 1.0, "%", "cloud_area_fraction", "Total cloud cover")
    ),
    "QV_S": _inst(
        "kg kg-1",
        Var(
            "hussfc",
            1.0,
            "1",
            "surface_specific_humidity",
            "Specific humidity at the surface (ground)",
        ),
    ),
    "U_10M": _inst(
        "m s-1",
        Var("uas", 1.0, "m s-1", "eastward_wind", "Eastward near-surface (10 m) wind"),
    ),
    "V_10M": _inst(
        "m s-1",
        Var(
            "vas", 1.0, "m s-1", "northward_wind", "Northward near-surface (10 m) wind"
        ),
    ),
    "WS_10M": _inst(
        "m s-1",
        Var("sfcWind", 1.0, "m s-1", "wind_speed", "Near-surface (10 m) wind speed"),
    ),
}
# 1hr/point, 3D on the 10 lowest model levels (full levels 111..120, dim lev;
# TKE on half levels 111..121, dim ilev). Heights vary in space (HHL).
POINT_3D = {
    "T": _inst("K", Var("ta", 1.0, "K", "air_temperature", "Air temperature")),
    "QV": _inst(
        "kg kg-1", Var("hus", 1.0, "1", "specific_humidity", "Specific humidity")
    ),
    "U": _inst("m s-1", Var("ua", 1.0, "m s-1", "eastward_wind", "Eastward wind")),
    "V": _inst("m s-1", Var("va", 1.0, "m s-1", "northward_wind", "Northward wind")),
    "P": _inst(
        "Pa",
        Var("pfull", 1.0, "Pa", "air_pressure", "Air pressure at model full levels"),
    ),
    "DEN": _inst("kg m-3", Var("rho", 1.0, "kg m-3", "air_density", "Air density")),
    "WS": _inst("m s-1", Var("wsp", 1.0, "m s-1", "wind_speed", "Wind speed")),
    "TKE": _inst(
        "J kg-1",
        Var(
            "tke",
            1.0,
            "m2 s-2",
            "specific_turbulent_kinetic_energy_of_air",
            "Turbulent kinetic energy (half levels)",
        ),
    ),
}
# 1hr/mean, stamped at the start of the hour. TOT_PREC: 1 h sums (stepRange
# k-1..k). ASWDIR_S, ASWDIFD_S, EVAPT: means since the cycle start (0-k h),
# de-averaged. EVAPT: the GRIB units "kg**-2 s**-1" are a typo for kg m-2 s-1;
# negative is upward, so evspsbl (CMIP: positive upward) = -EVAPT.
MEAN_1H = {
    "TOT_PREC": Src(
        "accum_1h",
        "kg m-2",
        Var("pr", 1 / 3600, "kg m-2 s-1", "precipitation_flux", "Precipitation"),
    ),
    "ASWDIR_S": Src(
        "avg_since_start",
        "W m-2",
        Var(
            "rsdsdir",
            1.0,
            "W m-2",
            "surface_direct_downwelling_shortwave_flux_in_air",
            "Surface direct downwelling shortwave radiation",
        ),
    ),
    "ASWDIFD_S": Src(
        "avg_since_start",
        "W m-2",
        Var(
            "rsdsdif",
            1.0,
            "W m-2",
            "surface_diffuse_downwelling_shortwave_flux_in_air",
            "Surface diffuse downwelling shortwave radiation",
        ),
    ),
    "EVAPT": Src(
        "avg_since_start",
        "kg-2 s-1",
        Var(
            "evspsbl",
            -1.0,
            "kg m-2 s-1",
            "water_evapotranspiration_flux",
            "Evaporation including sublimation and transpiration",
        ),
    ),
}
# Daily extremes over the calendar day from the hourly files: each 3-hourly
# cycle has the extreme over 0-3 h (stepRange 0-3); the extreme of the day is
# the max/min over the 8 cycles 00..21 UTC. Not from the DWD daily files: their
# window is 21 UTC of the previous day to 23 UTC (28 % of the cells differ, up
# to 11 K).
DAILY_COMMENT = (
    "Daily {op} over the calendar day 00-24 UTC: {op} of the eight 0-3 h {ops} of "
    "the 3-hourly cycles 00..21 UTC (DWD ICON-DREAM hourly file, stepRange 0-3)."
)
DAY_MAX = {
    "TMAX_2M": Src(
        "cycle_max",
        "K",
        Var(
            "tasmax",
            1.0,
            "K",
            "air_temperature",
            "Daily maximum near-surface (2 m) air temperature",
        ),
    ),
    # max_i10fg: time maximum of the 10 m gust, not wind speed: wsgsmax
    "VMAX_10M": Src(
        "cycle_max",
        "m s-1",
        Var(
            "wsgsmax",
            1.0,
            "m s-1",
            "wind_speed_of_gust",
            "Daily maximum 10 m wind gust",
        ),
    ),
}
DAY_MIN = {
    "TMIN_2M": Src(
        "cycle_min",
        "K",
        Var(
            "tasmin",
            1.0,
            "K",
            "air_temperature",
            "Daily minimum near-surface (2 m) air temperature",
        ),
    ),
}
# Static fields from the constant file. HHL: geometric height of the half
# levels above sea level; zg on full levels is the mean of two half levels.
ZG = Var(
    "zg",
    1.0,
    "m",
    "altitude",
    "Height above sea level of model full levels (mean of the half levels)",
)
ZGHALF = Var(
    "zghalf", 1.0, "m", "altitude", "Height above sea level of model half levels"
)
OROG = Var("orog", 1.0, "m", "surface_altitude", "Surface Altitude")
SFTLF = Var(
    "sftlf",
    100.0,
    "%",
    "land_area_fraction",
    "Percentage of the Grid Cell Occupied by Land (Including Lakes)",
)
FX_UNITS = {"HSURF": "m", "lsm": "(0 - 1)"}
SOURCES = {
    "1hr/point": {**POINT_2D, **POINT_3D},
    "1hr/mean": MEAN_1H,
    "day/max": DAY_MAX,
    "day/min": DAY_MIN,
}
VERTICAL = {
    "generalVerticalLayer": (
        "lev",
        "model full level number (1 = model top, 120 = lowest level)",
    ),
    "generalVertical": (
        "ilev",
        "model half level number (1 = model top, 121 = surface)",
    ),
}
INDEX = "{path}.{short_hash}.idx"


def _months(start: datetime, end: datetime) -> list[tuple[int, int]]:
    year, month = start.year, start.month
    out = []
    while datetime(year, month, 1) < end:
        out.append((year, month))
        year, month = year + month // 12, month % 12 + 1
    return out


def files(group: str, start: datetime, end: datetime) -> list[str]:
    """One file per variable and month; the constant file for ``1hr/point``."""
    out = []
    for var in SOURCES[group]:
        for year, month in _months(start, end):
            name = f"ICON-DREAM-Global_{year:04d}{month:02d}_{var}_hourly.grb"
            out.append(f"{BASE}/hourly/{var}/{name}")
    if any(v in POINT_3D for v in SOURCES[group]):
        # needed by every task, so the raw cleanup never deletes it
        out.append(f"{BASE}/{CONSTANT_FILE}")
    return out


def _convert(da: xr.DataArray, original: str, out: Var) -> xr.DataArray:
    """*da* renamed, scaled, float32, with CF attributes and its source name."""
    import numpy as np

    if out.factor != 1.0:
        da = da * np.float32(out.factor)
    attrs = {"units": out.units, "long_name": out.long_name, "original_name": original}
    if out.standard_name:
        attrs["standard_name"] = out.standard_name
    attrs["source_grid"] = SOURCE_GRID
    result = da.astype("float32").rename(out.name)
    result.attrs, result.encoding = attrs, {}
    return result


def _month_of(path: Path) -> Any:
    """Return the month of ``ICON-DREAM-Global_<YYYYMM>_<VAR>_hourly.grb``."""
    import pandas as pd

    return pd.Period(path.name.split("_")[1], freq="M")


def _open_grib(path: Path, src: Src) -> tuple[xr.Dataset, xr.DataArray]:
    import xarray as xr

    ds = xr.open_dataset(
        path,
        engine="cfgrib",
        chunks={"time": 1, "step": 1},
        backend_kwargs={"indexpath": INDEX},
    )
    (name,) = ds.data_vars
    da = ds[name]
    units = str(da.attrs.get("units", "")).replace("**", "")  # GRIB: "m s**-1"
    if units != src.units:
        raise ValueError(f"{path.name}: units {units!r}, expected {src.units!r}")
    if da.attrs.get("GRIB_numberOfPoints") not in (None, CELLS):
        raise ValueError(f"{path.name}: {da.attrs.get('GRIB_numberOfPoints')} points")
    return ds, da


def _flatten(da: xr.DataArray, times: Any) -> xr.DataArray:
    """(time, step, [z,] values) to (time, [z,] cell) with *times* (C order)."""
    da = da.stack(_t=("time", "step"))
    da = da.transpose(
        "_t", *[d for d in da.dims if d not in ("_t", "values")], "values"
    )
    da = da.drop_vars([c for c in da.coords if c not in VERTICAL]).rename(
        {"_t": "time", "values": "cell"}
    )
    for old, (new, long_name) in VERTICAL.items():
        if old in da.dims:
            da = da.rename({old: new})
            attrs = {"long_name": long_name, "axis": "Z", "positive": "down"}
            da = da.assign_coords({new: (new, da[new].values.astype("int32"), attrs)})
    return da.assign_coords(time=times).sortby("time")


def _check_step_type(path: Path, da: xr.DataArray, expected: str) -> None:
    if da.attrs.get("GRIB_stepType") != expected:
        raise ValueError(
            f"{path.name}: stepType {da.attrs.get('GRIB_stepType')!r}, "
            f"expected {expected}"
        )


def _open_extreme(path: Path, var: str, src: Src) -> xr.DataArray:
    import numpy as np

    ds, da = _open_grib(path, src)
    month = _month_of(path)
    op = src.decode.split("_")[1]
    _check_step_type(path, da, op)
    three = np.timedelta64(3, "h")
    if three not in ds["step"].values:
        raise ValueError(f"{path.name}: no 0-3 h step")
    da = da.sel(step=three)
    da = da.drop_vars([c for c in da.coords if c != "time"]).rename({"values": "cell"})
    days = da["time"].values.astype("datetime64[D]")  # cycle start
    first = np.datetime64(month.start_time.floor("D"), "D")
    last = np.datetime64(month.end_time.floor("D"), "D")
    keep = (days >= first) & (days <= last)
    da, days = da.isel(time=keep), days[keep]
    counts = np.unique(days, return_counts=True)[1]
    if not (counts == 8).all():
        raise ValueError(f"{path.name}: days with {sorted(set(counts))} cycles, not 8")
    da = da.assign_coords(day=("time", days.astype("datetime64[ns]")))
    grouped = da.groupby("day")
    da = grouped.max("time") if op == "max" else grouped.min("time")
    da = da.rename({"day": "time"}).transpose("time", "cell")
    out = _convert(da, var, src.out)
    words = (
        {"op": "maximum", "ops": "maxima"}
        if op == "max"
        else {
            "op": "minimum",
            "ops": "minima",
        }
    )
    out.attrs["comment"] = DAILY_COMMENT.format(**words)
    return out


def _open_one(path: Path, var: str, src: Src) -> xr.DataArray:
    """Return one variable-month on (time, [z,] cell), clipped to its month."""
    import numpy as np
    import xarray as xr

    if src.decode in ("cycle_max", "cycle_min"):
        return _open_extreme(path, var, src)
    ds, da = _open_grib(path, src)
    month = _month_of(path)
    valid = ds["valid_time"].values.ravel()  # end of the step for sums and means
    hour = np.timedelta64(1, "h")
    if src.decode == "instant":
        _check_step_type(path, da, "instant")
        da = _flatten(da, valid)
    elif src.decode == "accum_1h":
        _check_step_type(path, da, "accum")
        # 1 h sums (stepRange 0-1, 1-2, 2-3): interval start = valid time - 1 h
        da = _flatten(da, valid - hour)
    elif src.decode == "avg_since_start":
        _check_step_type(path, da, "avg")
        # A(0-k) = mean since the cycle start;
        # mean of hour k = k A(0-k) - (k-1) A(0-(k-1))
        k = (ds["step"] / hour).astype("float32")
        if not np.array_equal(k.values, [1, 2, 3]):
            raise ValueError(f"{path.name}: steps {k.values}, expected 1, 2, 3 h")
        previous = xr.where(k == 1, 0.0, da.shift(step=1))
        da = (k * da - (k - 1) * previous).astype("float32")
        da = _flatten(da, valid - hour)
    else:
        raise ValueError(src.decode)
    first, last = month.start_time, month.end_time.floor("h")
    return _convert(da.sel(time=slice(first, last)), var, src.out)


def _open_heights(path: Path) -> list[xr.DataArray]:
    """Return zg (lev 111..120) and zghalf (ilev 111..121) from HHL, no time."""
    import numpy as np
    import xarray as xr

    ds = xr.open_dataset(
        path,
        engine="cfgrib",
        backend_kwargs={
            "indexpath": INDEX,
            "filter_by_keys": {"typeOfLevel": "generalVertical"},
        },
    )
    hhl = ds["HHL"]
    if str(hhl.attrs.get("units")) != "m":
        raise ValueError(f"{path.name}: HHL units {hhl.attrs.get('units')!r}")
    hhl = (
        hhl.drop_vars([c for c in hhl.coords if c != "generalVertical"])
        .rename({"values": "cell", "generalVertical": "ilev"})
        .sel(ilev=slice(111, 121))
    )
    z = {"axis": "Z", "positive": "down"}
    half = hhl.assign_coords(
        ilev=(
            "ilev",
            hhl["ilev"].values.astype("int32"),
            {"long_name": VERTICAL["generalVertical"][1], **z},
        )
    )
    values = 0.5 * (
        half.isel(ilev=slice(0, 10)).values + half.isel(ilev=slice(1, 11)).values
    )
    lev = np.arange(111, 121, dtype="int32")
    full = xr.DataArray(
        values,
        dims=("lev", "cell"),
        coords={
            "lev": ("lev", lev, {"long_name": VERTICAL["generalVerticalLayer"][1], **z})
        },
    )
    return [_convert(full, "HHL", ZG), _convert(half, "HHL", ZGHALF)]


def _open_fx(path: Path) -> list[xr.DataArray]:
    """Return orog (HSURF, m) and sftlf (lsm, fraction to %), no time."""
    import xarray as xr

    out = []
    for name, var in (("HSURF", OROG), ("lsm", SFTLF)):
        ds = xr.open_dataset(
            path,
            engine="cfgrib",
            backend_kwargs={"indexpath": INDEX, "filter_by_keys": {"shortName": name}},
        )
        da = ds[name]
        if str(da.attrs.get("units")) != FX_UNITS[name]:
            raise ValueError(f"{path.name}: {name} units {da.attrs.get('units')!r}")
        da = da.drop_vars(list(da.coords)).rename({"values": "cell"})
        out.append(_convert(da, name, var))
    return out


def open_files(paths: list[str], group: str) -> xr.Dataset:
    """Return the variables of *group* on (time, [z,] cell); static ones no time."""
    import xarray as xr

    heights = [Path(p) for p in paths if p.endswith(CONSTANT_FILE)]
    by_var: dict[str, list[Path]] = {}
    for p in paths:
        if not p.endswith(CONSTANT_FILE):
            by_var.setdefault(Path(p).parent.name, []).append(Path(p))
    fields = []
    for var, src in SOURCES[group].items():
        if var not in by_var:
            continue  # missing on the server: the runner fills whole steps with NaN
        parts = [_open_one(p, var, src) for p in sorted(by_var[var], key=_month_of)]
        fields.append(xr.concat(parts, dim="time") if len(parts) > 1 else parts[0])
    for path in heights:
        fields.extend(_open_heights(path))
        fields.extend(_open_fx(path))
    ds = xr.merge(fields, join="outer", compat="override")
    if "rsdsdir" in ds and "rsdsdif" in ds:
        rsds = (ds["rsdsdir"] + ds["rsdsdif"]).astype("float32")
        rsds.attrs = {
            **ds["rsdsdir"].attrs,
            "standard_name": "surface_downwelling_shortwave_flux_in_air",
            "long_name": "Surface downwelling shortwave radiation",
            "original_name": "ASWDIR_S + ASWDIFD_S",
        }
        ds["rsds"] = rsds
    ds.attrs = {"source_grid_uuid": GRID_UUID}
    return ds


def grid(group: str, sample: xr.Dataset, fetch: Callable[[str], str]) -> xr.Dataset:
    """ICON cell centres and triangle vertices (radians), dim ``cell``."""
    import xarray as xr

    with xr.open_dataset(fetch(GRID_URL)) as g:
        uuid = str(g.attrs.get("uuidOfHGrid", "")).replace("-", "")
        if uuid != GRID_UUID:
            raise ValueError(f"grid file uuid {uuid} is not {GRID_UUID}")
        return g[["clon", "clat", "clon_vertices", "clat_vertices"]].load()


def cell_area(
    group: str, sample: xr.Dataset, fetch: Callable[[str], str]
) -> xr.DataArray:
    """Cell areas from the grid file."""
    import xarray as xr

    with xr.open_dataset(fetch(GRID_URL)) as g:
        area: xr.DataArray = g["cell_area"].load()
        return area
