"""CERES SYN1deg-1Hour Edition 4B, NASA LaRC ASDC (Earthdata login).

SYN1deg files are HDF4 (HDF-EOS, read with pyhdf), one per day: 24 hourly means
(``gmt_hr_index`` 1..24 = 00-01 .. 23-24 UTC), 1 deg, lat 89.5N..89.5S, lon
-179.5..179.5, fill 3.4e38. The 6-digit configuration code in the file name
changes over the record, so the file names come from a CMR granule search,
cached in ``$RECIPE_CACHE``. There are no granules 2022-04-01..2022-12-31 (a gap
in the 1Hour product): those days are NaN.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import xarray as xr

logger = logging.getLogger(__name__)

CMR = "https://cmr.earthdata.nasa.gov/search/granules.json"
COLLECTION = "C3181056140-LARC_CLOUD"  # CER_SYN1deg-1Hour_Terra-Aqua-NOAA20_Edition4B
SHORT_NAME = "CER_SYN1deg-1Hour_Terra-Aqua-NOAA20_Edition4B"
BASE = f"https://data.asdc.earthdata.nasa.gov/asdc-prod-protected/CERES/{SHORT_NAME}"
FILL = 3.0e38  # source _FillValue 3.4028235e38; anything above is missing
SFC = 5  # "6 = Surface" on the `level` axis (1 = TOA 30 km, 2..5 = 70 .. 850 hPa)
TOTAL = 4  # "5 = Total (50 mb - Surface)" on the `cloud_layer` axis
SOURCE_GRID = "ceres_syn1deg_1deg"

# (SDS, index on its first axis or None): (name, standard_name, long_name).
# Fluxes positive in their direction (CMIP). TOA: observed (CERES + GEO, obs_);
# surface: computed and adjusted to the observed TOA fluxes (adj_, the
# recommended SYN surface fluxes, used in EBAF-Surface). All in W m-2 but clt.
VARIABLES = {
    ("toa_sw_insol", None): (
        "rsdt",
        "toa_incoming_shortwave_flux",
        "TOA Incident Shortwave Radiation",
    ),
    ("obs_all_toa_sw", None): (
        "rsut",
        "toa_outgoing_shortwave_flux",
        "TOA Outgoing Shortwave Radiation",
    ),
    ("obs_all_toa_lw", None): (
        "rlut",
        "toa_outgoing_longwave_flux",
        "TOA Outgoing Longwave Radiation",
    ),
    ("obs_clr_toa_sw", None): (
        "rsutcs",
        "toa_outgoing_shortwave_flux_assuming_clear_sky",
        "TOA Outgoing Clear-Sky Shortwave Radiation",
    ),
    ("obs_clr_toa_lw", None): (
        "rlutcs",
        "toa_outgoing_longwave_flux_assuming_clear_sky",
        "TOA Outgoing Clear-Sky Longwave Radiation",
    ),
    ("adj_all_sw_dn", SFC): (
        "rsds",
        "surface_downwelling_shortwave_flux_in_air",
        "Surface Downwelling Shortwave Radiation",
    ),
    ("adj_all_sw_up", SFC): (
        "rsus",
        "surface_upwelling_shortwave_flux_in_air",
        "Surface Upwelling Shortwave Radiation",
    ),
    ("adj_all_lw_dn", SFC): (
        "rlds",
        "surface_downwelling_longwave_flux_in_air",
        "Surface Downwelling Longwave Radiation",
    ),
    ("adj_all_lw_up", SFC): (
        "rlus",
        "surface_upwelling_longwave_flux_in_air",
        "Surface Upwelling Longwave Radiation",
    ),
    ("adj_clr_sw_dn", SFC): (
        "rsdscs",
        "surface_downwelling_shortwave_flux_in_air_assuming_clear_sky",
        "Surface Downwelling Clear-Sky Shortwave Radiation",
    ),
    ("adj_clr_lw_dn", SFC): (
        "rldscs",
        "surface_downwelling_longwave_flux_in_air_assuming_clear_sky",
        "Surface Downwelling Clear-Sky Longwave Radiation",
    ),
    ("obs_cld_amount", TOTAL): (
        "clt",
        "cloud_area_fraction",
        "Total Cloud Cover Percentage",
    ),
}


def _cache() -> Path:
    folder = os.environ.get("RECIPE_CACHE")
    if not folder:
        raise RuntimeError("RECIPE_CACHE is not set (the runner sets it)")
    return Path(folder)


def _granules(last: datetime) -> dict[str, str]:
    """Return ``{YYYYMMDD: granule name}`` of the collection, from a cached listing.

    The listing (whole record, a few seconds) is fetched again when it does not
    reach *last* and is older than a day: ASDC adds new days with some delay.
    """
    import requests

    cache = _cache() / "granules_1hour.tsv"
    if cache.exists():
        names = cache.read_text().split()
        stale = time.time() - cache.stat().st_mtime > 86400
        if names and (names[-1].rsplit(".", 1)[1] >= f"{last:%Y%m%d}" or not stale):
            return {n.rsplit(".", 1)[1]: n for n in names}
    names, headers = [], {}
    while True:
        params = {
            "collection_concept_id": COLLECTION,
            "page_size": 2000,
            "sort_key": "start_date",
        }
        r = requests.get(CMR, params=params, headers=headers, timeout=120)
        r.raise_for_status()
        entries = r.json()["feed"]["entry"]
        names += [e["title"] for e in entries]
        if len(entries) < 2000 or "CMR-Search-After" not in r.headers:
            break
        headers = {"CMR-Search-After": r.headers["CMR-Search-After"]}
    names = sorted(set(names), key=lambda n: n.rsplit(".", 1)[1])
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_name(cache.name + f".{os.getpid()}")
    tmp.write_text("\n".join(names) + "\n")
    tmp.rename(cache)
    logger.info("CERES: %d granules listed (%s .. %s)", len(names), names[0], names[-1])
    return {n.rsplit(".", 1)[1]: n for n in names}


def files(group: str, start: datetime, end: datetime) -> list[str]:
    """One file per day; days without a granule are left out (NaN)."""
    day = start.replace(hour=0, minute=0, second=0, microsecond=0)
    days = []
    while day < end:
        days.append(day)
        day += timedelta(days=1)
    granules = _granules(days[-1])
    out = []
    for d in days:
        name = granules.get(f"{d:%Y%m%d}")
        if name is not None:
            out.append(f"{BASE}/{d:%Y.%m.%d}/{name}")
    return out


def _read(path: str) -> xr.Dataset:
    """One day file: the variables on (time, lat, lon), lat ascending."""
    import numpy as np
    import pandas as pd
    import xarray as xr
    from pyhdf.SD import SD, SDC  # HDF4

    f = SD(path, SDC.READ)
    try:
        lat = f.select("latitude")[:].astype("float64")
        lon = f.select("longitude")[:].astype("float64")
        hours = f.select("gmt_hr_index")[:]
        out = {}
        for (sds, index), (name, standard, long_name) in VARIABLES.items():
            data = f.select(sds)
            values = (data[index] if index is not None else data[:]).astype("float32")
            values[~(values < FILL)] = np.nan
            da = xr.DataArray(values, dims=("time", "lat", "lon"), name=name)
            da.attrs = {
                "units": "%" if name == "clt" else "W m-2",
                "long_name": long_name,
                "original_name": sds if index is None else f"{sds}[{index}]",
                "standard_name": standard,
                "source_grid": SOURCE_GRID,
            }
            out[name] = da
    finally:
        f.end()
    day = pd.Timestamp(Path(path).name.rsplit(".", 1)[1])
    offsets = pd.to_timedelta(hours.astype("int64") - 1, "h")
    times = (day + offsets).values.astype("datetime64[ns]")
    lat_da = xr.DataArray(
        lat, dims="lat", attrs={"units": "degrees_north", "standard_name": "latitude"}
    )
    lon_da = xr.DataArray(
        lon, dims="lon", attrs={"units": "degrees_east", "standard_name": "longitude"}
    )
    ds = xr.Dataset(out, coords={"time": times, "lat": lat_da, "lon": lon_da})
    return ds.sortby("lat")


def open_files(paths: list[str], group: str) -> xr.Dataset:
    """Return the 12 variables on (time, lat, lon), float32, missing values NaN."""
    import xarray as xr

    ds = xr.concat([_read(p) for p in paths], dim="time")
    ds.attrs = {}
    return ds.transpose("time", "lat", "lon")
