"""Weights, pyramid and store layout (chunks, shards, metadata)."""

from __future__ import annotations

import logging
import os
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from .settings import (
    BYTES,
    CHUNK_CELL,
    CHUNK_TIME,
    ELLIPSOID,
    METHOD,
    MIN_VALID_FRACTION,
)

if TYPE_CHECKING:
    import numpy as np
    import xarray as xr

    from .store import Group, Store

logger = logging.getLogger(__name__)


def srun_one_cpu_per_rank() -> None:
    """Let grid-doctor's ``srun -n <nproc>`` inside a one-task job start one-CPU ranks.

    The step inherits --cpus-per-task and asks for nproc x cpus CPUs otherwise
    ("More processors requested than permitted"). No effect outside Slurm.
    """
    for name in ("SLURM_CPUS_PER_TASK", "SLURM_TRES_PER_TASK"):
        os.environ.pop(name, None)
    os.environ["SRUN_CPUS_PER_TASK"] = "1"


def weights(
    store: Store, group: Group, sample: xr.Dataset, cache: str, nproc: int
) -> str:
    """Conservative weights from the source grid to the finest level (cached)."""
    import grid_doctor as gd

    srun_one_cpu_per_rank()
    path = gd.cached_weights(
        store.grid(group, sample),
        level=group.level,
        method=METHOD,
        store=cache or None,
        ellipsoid=ELLIPSOID,
        prefer_offline=True,
        nproc=nproc,
    )
    logger.info(
        "%s %s: weights to level %d: %s", store.name, group.name, group.level, path
    )
    return str(path)


def build(
    group: Group, source: xr.Dataset, weights_path: str, backend: str = "numba"
) -> dict[int, xr.Dataset]:
    """Return the lazy pyramid of *source*: remapped, then coarsened."""
    import grid_doctor as gd

    if not Path(weights_path).exists():
        raise FileNotFoundError(f"weight file {weights_path} is gone; compute it again")
    pyramid: dict[int, xr.Dataset] = gd.create_healpix_pyramid(
        source,
        max_level=group.level,
        weights_path=weights_path,
        method=METHOD,
        ellipsoid=ELLIPSOID,
        backend=backend,
        min_valid_fraction=MIN_VALID_FRACTION,
    )
    return pyramid


def shard_cells(
    chunk_cells: int, ncell: int, shard_mib: int, steps: int = CHUNK_TIME
) -> int:
    """Cells per shard.

    The chunk's cells times the largest power of 2 within *shard_mib* that
    divides the level; the whole level if it fits.

    >>> shard_cells(4**8, 12 * 4**10, 32)
    524288
    >>> shard_cells(4**8, 12 * 4**8, 32)
    262144
    >>> shard_cells(4**8, 12 * 4**7, 32)
    196608
    """
    limit = shard_mib * 2**20
    cells = chunk_cells
    while ncell % (cells * 2) == 0 and steps * cells * 2 * BYTES <= limit:
        cells *= 2
    if steps * ncell * BYTES <= limit:
        cells = ncell
    return cells


def bitround(da: xr.DataArray, keepbits: int) -> xr.DataArray:
    """*da* (float32) with mantissas rounded to *keepbits* bits; NaN kept."""
    import dask.array
    import numcodecs
    import numpy as np

    codec = numcodecs.BitRound(keepbits=keepbits)

    def _round(a: np.ndarray) -> np.ndarray:
        out: np.ndarray = (
            codec.encode(np.ascontiguousarray(a)).view(np.float32).reshape(a.shape)
        )
        return out

    if isinstance(da.data, dask.array.Array):  # a name: dask does not hash the closure
        data = da.data.map_blocks(
            _round, dtype=np.float32, name=f"bitround-{keepbits}-{uuid.uuid4().hex}"
        )
    else:
        data = _round(da.values)
    out = da.copy(data=data)
    out.attrs.update(
        bitround_keepbits=keepbits,
        lossy_compression=f"mantissa rounded to nearest with {keepbits} of 23 bits "
        "kept "
        f"(numcodecs BitRound); max relative error 2**-{keepbits + 1}",
    )
    return out


def layout(
    group: Group,
    attrs: Callable[[int], dict[str, Any]],
    pyramid: dict[int, xr.Dataset],
    shard_mib: int,
    dask_chunks: Literal["chunk", "shard"],
    keepbits: dict[str, int] | None = None,
    shard_steps: Callable[[int], int] | None = None,
    keepbits_default: int | None = None,
) -> tuple[dict[int, xr.Dataset], dict[int, dict[str, dict[str, Any]]]]:
    """Every level in float32 with metadata, dask chunks and zarr encoding.

    *keepbits*: mantissa bits kept per variable (bit rounding of every level after
    the coarsening, so errors do not add up down the pyramid); only time-dependent
    variables. *keepbits_default*: bits for time-dependent variables not listed.

    Dimensions other than time and cell (levels, bands) get chunk 1. "chunk":
    dask chunks = zarr chunks (for the init); "shard": one dask chunk per shard
    (what a write task hands over).
    """
    out: dict[int, xr.Dataset] = {}
    encoding: dict[int, dict[str, dict[str, Any]]] = {}
    for level, ds in pyramid.items():
        ncell = ds.sizes[
            "cell"
        ]  # 12 * 4**level for full-sphere levels; fewer if regional
        chunk_cell = min(CHUNK_CELL, ncell)
        sizes = {"time": CHUNK_TIME, "cell": chunk_cell}
        steps = shard_steps(level) if shard_steps else CHUNK_TIME
        shards = {
            "time": steps,
            "cell": shard_cells(chunk_cell, ncell, shard_mib, steps),
        }
        ds = ds.map(lambda v: v.astype("float32"), keep_attrs=True)
        other = {str(d): 1 for d in ds.dims if d not in ("time", "cell")}
        use = {**other, **(sizes if dask_chunks == "chunk" else shards)}
        # a token, so dask does not hash the in-memory data to name the chunks
        ds = ds.chunk(
            {d: s for d, s in use.items() if d in ds.dims}, token=uuid.uuid4().hex
        )
        bits = dict(keepbits or {})
        if keepbits_default is not None:
            for name, var in ds.data_vars.items():
                if "time" in var.dims:
                    bits.setdefault(str(name), keepbits_default)
        for name, kept in bits.items():
            if name in ds.data_vars and "time" in ds[name].dims:
                ds[name] = bitround(ds[name], kept)
        ds.attrs.update(attrs(level))
        ds.attrs["cell_methods"] = group.cell_methods
        if "crs" in ds.variables:  # easygems convention: viewers (gridlook) read the
            # grid from it, needed for regional levels whose length is not 12 * nside**2
            ds["crs"].attrs.update(healpix_nside=2**level, healpix_order="nest")
        for var in ds.data_vars.values():  # static fields (no time) have no time method
            var.attrs["cell_methods"] = (
                group.cell_methods if "time" in var.dims else "area: mean"
            )
        ds["time"].attrs.update(
            standard_name="time",
            axis="T",
            comment=f"time stamp marks the {group.time_stamp} of the interval"
            if group.time_stamp != "point"
            else "instantaneous",
        )
        time_encoding = {
            "units": group.time_units,
            "calendar": "standard",
            "dtype": "int64",
        }
        ds.variables["time"].encoding = dict(time_encoding)
        grow = shards["time"] > CHUNK_TIME
        both = {**other, **sizes}
        outer = {**other, **shards}
        encoding[level] = {
            str(name): {
                "chunks": tuple(
                    sizes[d] if d == "time" and grow else min(both[d], ds.sizes[d])
                    for d in map(str, var.dims)
                ),
                # time not clamped: the plan's template has one chunk of steps,
                # the store the whole axis
                "shards": tuple(
                    outer[d] if d == "time" and grow else min(outer[d], ds.sizes[d])
                    for d in map(str, var.dims)
                ),
                "dtype": "float32",
            }
            for name, var in ds.data_vars.items()
        }
        # grid-doctor writes the coordinates with the init's encoding mapping, not
        # with the coordinate's own encoding: without this the units become
        # "<step> since <first time>".
        encoding[level]["time"] = dict(time_encoding)
        out[level] = ds
    return out, encoding


def stretch(pyramid: dict[int, xr.Dataset], times: np.ndarray) -> dict[int, xr.Dataset]:
    """*pyramid* (first time steps) with the full time axis: shapes and metadata.

    Static variables (no time dimension) are kept with their data.
    """
    import dask.array
    import xarray as xr

    out = {}
    for level, ds in pyramid.items():
        fields: dict[str, Any] = {}
        for name, var in ds.data_vars.items():
            if "time" not in var.dims:
                fields[str(name)] = var
                continue
            shape = (len(times), *var.shape[1:])
            fields[str(name)] = (
                var.dims,
                dask.array.empty(shape, chunks=var.data.chunksize, dtype=var.dtype),
                var.attrs,
            )
        coords = {k: c for k, c in ds.coords.items() if "time" not in c.dims}
        template = xr.Dataset(fields, coords=coords, attrs=ds.attrs).assign_coords(
            time=("time", times, ds["time"].attrs)
        )
        template.variables["time"].encoding = dict(ds.variables["time"].encoding)
        out[level] = template
    return out
