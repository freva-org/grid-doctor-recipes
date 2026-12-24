"""Regional (sparse) pyramids: only the cells of the level-N blocks of a domain.

grid-doctor remaps to the full sphere (50M cells at level 11) and coarsens it;
for a regional source almost all of that is empty. Here the weight matrix is
cut to the rows of the stored cells and applied with grid-doctor's own kernel;
the coarser levels are means over the valid finest-level cells (sums and counts
carried down, as grid-doctor does), valid if at least MIN_VALID_FRACTION of
them are. Checked against grid-doctor's dense path and ``select_cells`` on
NUKLEUS data: same cells, NaN pattern, values within 4e-8 of the field maximum
(float32 rounding).

Coordinates and metadata come from grid-doctor (``attach_cell_coords`` and a
one-step dense remap per process), so the levels look like the ones
``gd.select_cells`` makes.
"""

from __future__ import annotations

import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any, ClassVar

import numpy as np

from .settings import ELLIPSOID, METHOD, MIN_VALID_FRACTION, NETCDF_LOCK

if TYPE_CHECKING:
    import xarray as xr

logger = logging.getLogger(__name__)

_EPS = 1e-9
PYRAMID_THREADS = 8


def block_cells(rows: np.ndarray, level: int, block: int) -> dict[int, np.ndarray]:
    """Return per level *block*..*level* the cells of the blocks that hold *rows*.

    *rows* are cells of level *level*; the result is sorted (nested order).
    """
    parents = np.unique(np.asarray(rows, dtype=np.int64) >> (2 * (level - block)))
    out = {}
    for lvl in range(block, level + 1):
        n = 4 ** (lvl - block)
        out[lvl] = (
            parents[:, None] * n + np.arange(n, dtype=np.int64)[None, :]
        ).ravel()
    return out


def coarsen(
    fine: np.ndarray,
    level: int,
    block: int,
    min_valid_fraction: float = MIN_VALID_FRACTION,
) -> dict[int, np.ndarray]:
    """Return levels *level*-1 .. *block* of *fine*.

    *fine* is ``(..., ncell)`` with whole level-*block* blocks in nested order.
    A cell is the mean of the valid finest-level cells below it, NaN if fewer
    than *min_valid_fraction* of them are valid (grid-doctor's rule).
    """
    valid = np.isfinite(fine)
    sums = np.where(valid, fine, np.float32(0))  # the first sum is in float64
    counts = valid
    out = {}
    for lvl in range(level - 1, block - 1, -1):
        sums = sums.reshape(*sums.shape[:-1], -1, 4).sum(-1, dtype=np.float64)
        counts = counts.reshape(*counts.shape[:-1], -1, 4).sum(-1, dtype=np.int32)
        need = max(1, int(np.ceil(min_valid_fraction * 4 ** (level - lvl) - _EPS)))
        with np.errstate(invalid="ignore", divide="ignore"):
            out[lvl] = np.where(counts >= need, sums / counts, np.nan).astype(
                np.float32
            )
    return out


class SparseRemap:
    """Remap a regional source to the level-*block* blocks it touches."""

    _cache: ClassVar[dict[tuple[str, int, int], SparseRemap]] = {}
    _lock = threading.Lock()

    def __init__(self, weights_path: str, level: int, block: int, sample: xr.Dataset):
        """Read the weights once and prepare the coordinates of every level."""
        import grid_doctor as gd
        import xarray as xr
        from grid_doctor.remap._apply import _read_weight_file
        from grid_doctor.select import attach_cell_coords

        self.level, self.block = level, block
        with NETCDF_LOCK:
            matrix = _read_weight_file(weights_path).matrix.tocsr()
        rows = np.flatnonzero(np.diff(matrix.indptr) > 0)
        self.cells = block_cells(rows, level, block)
        self.matrix = matrix[self.cells[level]]
        self.n_source = int(matrix.shape[1])
        # metadata as grid-doctor writes it: one dense remap step of one variable
        name = next(n for n, v in sample.data_vars.items() if v.ndim >= 2)
        one = sample[[name]]
        if "time" in one.dims:
            one = one.isel(time=[0])
        with NETCDF_LOCK:
            dense = gd.regrid_to_healpix(
                one.load(),
                level,
                weights_path=weights_path,
                method=METHOD,
                ellipsoid=ELLIPSOID,
                cell_chunks=None,
            )
        finest = gd.select_cells(dense, self.cells[level], level=level)
        self.attrs: dict[str, Any] = dict(finest.attrs)
        self.var_attrs = {
            k: v
            for k, v in finest[name].attrs.items()
            if k.startswith("grid_") or k == "grid_mapping"
        }
        self.coords: dict[int, xr.Dataset] = {
            level: finest.drop_vars(list(finest.data_vars)).drop_dims(
                "time", errors="ignore"
            )
        }
        for lvl in range(block, level):
            crs = finest["crs"].copy()
            crs.attrs["refinement_level"] = lvl  # keeps the ellipsoid (WGS 84)
            empty = xr.Dataset(coords={"cell": ("cell", self.cells[lvl]), "crs": crs})
            coarse = attach_cell_coords(
                empty, self.cells[lvl], level=lvl, attrs=self.attrs
            )
            # what gd.coarsen_healpix records on a coarsened level
            coarse.attrs.update(
                grid_doctor_coarsen_mode="mean",
                grid_doctor_coarsened_from_level=level,
                grid_doctor_min_valid_fraction=MIN_VALID_FRACTION,
            )
            self.coords[lvl] = coarse
        logger.info(
            "sparse remap: %d source cells -> %d level-%d cells (%d level-%d blocks)",
            self.n_source,
            self.cells[level].size,
            level,
            self.cells[block].size,
            block,
        )

    @classmethod
    def get(
        cls, weights_path: str, level: int, block: int, sample: xr.Dataset
    ) -> SparseRemap:
        """Return the remap of a weight file (one per process, thread-safe)."""
        key = (weights_path, level, block)
        with cls._lock:
            if key not in cls._cache:
                cls._cache[key] = cls(weights_path, level, block, sample)
            return cls._cache[key]

    def pyramid(
        self, source: xr.Dataset, backend: str = "numba"
    ) -> dict[int, xr.Dataset]:
        """Return levels *level*..*block* of *source*, in memory.

        Variables are on the source grid in their last two dimensions; other
        dimensions (time, depth) are kept in front.
        """
        import xarray as xr
        from grid_doctor.remap._sparse import apply_weights_nd

        levels: dict[int, dict[str, xr.DataArray]] = {lvl: {} for lvl in self.coords}

        def one(item: tuple[Any, xr.DataArray]) -> tuple[Any, Any, dict[int, Any]]:
            name, var = item
            grid_dims = var.dims[-2:]
            values = np.asarray(var.values, dtype=np.float32)
            if values[..., 0, 0].size * self.n_source != values.size:
                raise ValueError(
                    f"{name}: {var.shape} does not end in the {self.n_source} "
                    f"source cells ({grid_dims})"
                )
            flat = values.reshape(*values.shape[:-2], self.n_source)
            # parallel=False: several threads call this at once (numba's default
            # threading layer must not be entered concurrently)
            fine = apply_weights_nd(
                flat,
                matrix=self.matrix,
                missing_policy="renormalize",
                backend=backend,
                parallel=False,
            ).astype(np.float32)
            coarse = coarsen(fine, self.level, self.block)
            return name, var, {self.level: fine, **coarse}

        # variables in parallel: 50 vars x 128 steps 98.5 s -> 16.1 s (8 threads)
        threads = int(os.environ.get("RECIPES_PYRAMID_THREADS", PYRAMID_THREADS))
        with ThreadPoolExecutor(max(1, threads)) as pool:
            for name, var, data in pool.map(one, list(source.data_vars.items())):
                attrs = {**var.attrs, **self.var_attrs}
                for lvl, arr in data.items():
                    levels[lvl][str(name)] = xr.DataArray(
                        arr, dims=(*var.dims[:-2], "cell"), attrs=attrs
                    )
        out = {}
        for lvl, data_vars in levels.items():
            coords = {"time": source["time"]} if "time" in source.coords else {}
            ds = xr.Dataset(data_vars, coords=coords)
            ds = ds.assign_coords(self.coords[lvl].coords)
            ds.attrs = {**self.attrs, **dict(self.coords[lvl].attrs)}
            out[lvl] = ds
        return out
