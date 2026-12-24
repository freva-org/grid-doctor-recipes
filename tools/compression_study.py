"""Lossy compression study with xbitinfo: keepbits per variable and their gain.

Method (Kloewer et al. 2021, Nat. Comput. Sci., doi:10.1038/s43588-021-00156-2):

- bit information along the cell dimension (nested order) with xbitinfo (python
  implementation, signed exponent), on the finest stored level;
- cells holding NaN in the sample are dropped first (the python implementation
  does not mask);
- keepbits with ``xb.get_keepbits`` for 99 / 99.9 / 99.99 % of the information,
  with xbitinfo's "Gradient" filter against artificial information in the last
  bits: ``xbitinfo`` is the plain python implementation; ``xbitinfo+sig`` adds
  the significance test of BitInformation.jl (the julia default): information
  below what a random bit pattern of the same sample size reaches with 99 %
  confidence is set to 0;
- rounding with ``xb.xr_bitround`` (numcodecs.BitRound, round to nearest).

Rounded values are stored as plain float32 with the usual codec (zstd), so any
zarr reader decodes them. Sizes are measured in the store chunk shape (16 time
steps x 4**8 cells).

Sample: up to 16 time steps x up to 8 blocks of 4**8 cells spread over the
level; for variables with a further dimension (lev, ilev) its middle element.
The recipe's ``[run] keepbits`` are max(keepbits at 99.9 %, 7).

Needs xbitinfo and scipy besides the ``run`` extra.

Usage: compression_study.py <out.jsonl> <store> <group/level> <var> [<var> ...]
"""

from __future__ import annotations

import json
import logging
import sys
import time

import numcodecs
import numpy as np
import xarray as xr
import xbitinfo as xb
from scipy.stats import norm

logging.getLogger().setLevel(logging.WARNING)

CHUNK_TIME, CHUNK_CELL, NBLOCKS = 16, 4**8, 8
INFLEVELS = [0.99, 0.999, 0.9999]
CONFIDENCE = 0.99
ZSTD = numcodecs.Zstd(level=0)  # what the stores use now


def sample(v: xr.DataArray) -> xr.DataArray:
    """Up to 16 steps x NBLOCKS spread blocks of 4**8 cells, NaN cells dropped."""
    sel = {d: v.sizes[d] // 2 for d in v.dims if d not in ("time", "cell")}
    if "time" in v.dims:
        sel["time"] = slice(0, CHUNK_TIME)
    v = v.isel(sel)
    ncell = v.sizes["cell"]
    if ncell > NBLOCKS * CHUNK_CELL:
        starts = (
            np.linspace(0, ncell - CHUNK_CELL, NBLOCKS).astype(int)
            // CHUNK_CELL
            * CHUNK_CELL
        )
        idx = np.concatenate([np.arange(s, s + CHUNK_CELL) for s in starts])
        v = v.isel(cell=idx)
    a = v.astype("float32").load()
    other = [d for d in a.dims if d != "cell"]
    ok = a.notnull().all(other) if other else a.notnull()
    return a.isel(cell=np.flatnonzero(ok.values)).transpose(..., "cell")


def significance(info: np.ndarray, n: int) -> np.ndarray:
    """Set information below the BitInformation.jl threshold for *n* pairs to 0."""
    p = 0.5 + norm.ppf(1 - (1 - CONFIDENCE) / 2) / (2 * np.sqrt(n))
    free = 1 + p * np.log2(p) + (1 - p) * np.log2(1 - p)
    return np.where(info > free, info, 0.0)


def keepbits(info: xr.Dataset) -> dict[str, int]:
    """Return keepbits per information level, with the Gradient filter."""
    kb = xb.get_keepbits(
        info,
        inflevel=INFLEVELS,
        information_filter="Gradient",
        threshold=0.7,
        tolerance=0.001,
    )
    var = next(iter(kb.data_vars))
    # negative when the level is reached inside the exponent bits: no mantissa bit
    return {
        f"{lv:g}": max(0, int(kb[var].sel(inflevel=lv).values.squeeze()))
        for lv in INFLEVELS
    }


def compressed(a: np.ndarray) -> tuple[float, float]:
    """Ratio over 4 MiB blocks in the chunk shape, and decode MB/s."""
    a = a.reshape(-1, a.shape[-1])
    raw = enc = 0
    tdec = 0.0
    for c0 in range(0, a.shape[-1], CHUNK_CELL):
        block = np.ascontiguousarray(a[:, c0 : c0 + CHUNK_CELL])
        e = ZSTD.encode(block)
        t = time.perf_counter()
        ZSTD.decode(e)
        tdec += time.perf_counter() - t
        raw += block.nbytes
        enc += len(e)
    return raw / enc, raw / 2**20 / tdec


def main() -> None:
    """Study the variables given on the command line, append one JSON line each."""
    out, store, path, *names = sys.argv[1:]
    ds = xr.open_zarr(store, group=path, chunks=None, consolidated=True)
    with open(out, "a") as f:
        for name in names:
            a = sample(ds[name])
            n = int(
                np.prod([s - (1 if d == "cell" else 0) for d, s in a.sizes.items()])
            )
            sds = a.to_dataset(name=name)
            info = xb.get_bitinformation(sds, dim="cell", implementation="python")
            bits = info[name].values.astype(float)
            info_sig = info.copy(deep=True)
            info_sig[name].values[:] = significance(bits, n)
            kb = {"xbitinfo": keepbits(info), "xbitinfo+sig": keepbits(info_sig)}
            vals = a.values
            std = float(vals.std()) or 1.0
            ratio0, dec0 = compressed(vals)
            rows = {}
            for k in sorted(
                {
                    *kb["xbitinfo"].values(),
                    *kb["xbitinfo+sig"].values(),
                    4,
                    7,
                    10,
                    12,
                    16,
                }
            ):
                r = xb.xr_bitround(sds, {name: k})[name].values
                err = (r - vals).ravel()
                nz = vals.ravel() != 0
                ratio, dec = compressed(r)
                rows[str(k)] = {
                    "ratio": ratio,
                    "dec_MBps": dec,
                    "max_abs_err": float(np.abs(err).max()),
                    "max_err_over_std": float(np.abs(err).max() / std),
                    "rmse_over_std": float(np.sqrt((err**2).mean()) / std),
                    "mean_bias_over_std": float(err.mean() / std),
                    "max_rel_err": float(
                        (np.abs(err[nz]) / np.abs(vals.ravel()[nz])).max()
                    )
                    if nz.any()
                    else 0.0,
                    "zeros_kept": bool((r.ravel()[~nz] == 0).all()),
                }
            row = {
                "store": store.rstrip("/").split("/")[-1],
                "group": path,
                "var": name,
                "units": ds[name].attrs.get("units"),
                "sample": dict(a.sizes),
                "pairs": n,
                "std": std,
                "zero_frac": float((vals == 0).mean()),
                "bitinfo": [round(x, 5) for x in bits.ravel()],
                "keepbits": kb,
                "lossless": {"ratio": ratio0, "dec_MBps": dec0},
                "bitround": rows,
            }
            f.write(json.dumps(row) + "\n")
            f.flush()
            k99 = kb["xbitinfo+sig"]["0.99"]
            print(
                f"{path} {name}: keepbits xbitinfo {kb['xbitinfo']} "
                f"+sig {kb['xbitinfo+sig']} | "
                f"lossless x{ratio0:.2f} | kb{k99} x{rows[str(k99)]['ratio']:.1f} "
                f"max err {rows[str(k99)]['max_err_over_std']:.2e} std",
                flush=True,
            )


if __name__ == "__main__":
    main()
