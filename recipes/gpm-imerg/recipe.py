"""GPM IMERG Final V07B, NASA GES DISC (Earthdata login).

Half-hourly HDF5 (0.1 deg, dims time, lon, lat) go to ``30min/mean``, monthly
HDF5 to ``mon/mean``. The daily files are not used: a daily mean is the mean of
the 30 min steps.

GES DISC limits bulk downloads (503, then refused connections). Where they have
the files, the half-hourly files come from the CEDA mirror (byte-identical,
anonymous) and, after the CEDA range, from NCAR GDEX (anonymous).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import xarray as xr

BASE = "https://gpm1.gesdisc.eosdis.nasa.gov/data/GPM_L3"
CEDA_BASE = "https://dap.ceda.ac.uk/badc/gpm/data/GPM-IMERG-v7"
CEDA_FIRST, CEDA_LAST = datetime(2000, 6, 1), datetime(2025, 6, 30, 23, 30)
GDEX_BASE = "https://data.gdex.ucar.edu/d731000/gpm_3imerghh_v07"
# The files say calendar "julian": continuous seconds since the GPS epoch.
EPOCH = "1980-01-06T00:00:00"

# source name: (output name, factor, units, standard_name, long_name).
# Units in the files: mm/hr, percent, none.
VARIABLES = {
    "precipitation": (
        "pr",
        1 / 3600,
        "kg m-2 s-1",
        "precipitation_flux",
        "Precipitation",
    ),
    "randomError": (
        "pr_random_error",
        1 / 3600,
        "kg m-2 s-1",
        None,
        "Random error of precipitation",
    ),
    "probabilityLiquidPrecipitation": (
        "pr_liquid_probability",
        1.0,
        "%",
        None,
        "Probability of liquid precipitation",
    ),
    "precipitationQualityIndex": (
        "pr_quality_index",
        1.0,
        "1",
        None,
        "Precipitation quality index",
    ),
}


def _half_hours(start: datetime, end: datetime) -> list[datetime]:
    t = start.replace(minute=30 if start.minute >= 30 else 0, second=0, microsecond=0)
    out = []
    while t < end:
        out.append(t)
        t += timedelta(minutes=30)
    return out


def _months(start: datetime, end: datetime) -> list[datetime]:
    t = datetime(start.year, start.month, 1)
    out = []
    while t < end:
        out.append(t)
        t = datetime(t.year + t.month // 12, t.month % 12 + 1, 1)
    return out


def _half_hour_url(t: datetime) -> str:
    stop = t + timedelta(minutes=29, seconds=59)
    minutes = t.hour * 60 + t.minute
    day = t.timetuple().tm_yday
    name = (
        f"3B-HHR.MS.MRG.3IMERG.{t:%Y%m%d}-S{t:%H%M%S}-E{stop:%H%M%S}."
        f"{minutes:04d}.V07B.HDF5"
    )
    if CEDA_FIRST <= t <= CEDA_LAST:
        return f"{CEDA_BASE}/{t:%Y}/{day:03d}/{name}"
    if t > CEDA_LAST:
        return f"{GDEX_BASE}/{t:%Y/%m/%d}/{name}"
    return f"{BASE}/GPM_3IMERGHH.07/{t:%Y}/{day:03d}/{name}"


def files(group: str, start: datetime, end: datetime) -> list[str]:
    """One file per time step."""
    if group == "30min/mean":
        return [_half_hour_url(t) for t in _half_hours(start, end)]
    return [
        f"{BASE}/GPM_3IMERGM.07/{t:%Y}/"
        f"3B-MO.MS.MRG.3IMERG.{t:%Y%m}01-S000000-E235959.{t:%m}.V07B.HDF5"
        for t in _months(start, end)
    ]


def open_files(paths: list[str], group: str) -> xr.Dataset:
    """Return the four variables on (time, lat, lon), float32, CMIP units."""
    import numpy as np
    import xarray as xr

    raw = xr.open_mfdataset(
        paths,
        engine="netcdf4",
        group="Grid",
        combine="nested",
        concat_dim="time",
        data_vars="minimal",
        coords="minimal",
        compat="override",
        chunks={"time": 1, "lat": -1, "lon": -1},
        decode_times=False,
    )
    seconds = raw["time"].values.astype("int64")
    fields = {}
    for source, (name, factor, units, standard, long_name) in VARIABLES.items():
        da = raw[source]
        if factor != 1.0:
            da = da * np.float32(factor)
        da = da.astype("float32").rename(name)
        da.attrs = {"units": units, "long_name": long_name, "original_name": source}
        if standard:
            da.attrs["standard_name"] = standard
        da.attrs["source_grid"] = "imerg_0.1deg"
        da.encoding = {}
        fields[name] = da
    ds = xr.Dataset(fields).drop_vars(
        [v for v in ("lat_bnds", "lon_bnds", "time_bnds") if v in raw],
        errors="ignore",
    )
    epoch = np.datetime64(EPOCH, "ns")
    ds = ds.assign_coords(time=epoch + seconds.astype("timedelta64[s]"))
    # float32 in the files: float64 so that the cell bounds for the weights are exact
    ds = ds.assign_coords(
        lat=ds["lat"].astype("float64").round(3),
        lon=ds["lon"].astype("float64").round(3),
    )
    return ds.transpose("time", "lat", "lon")
