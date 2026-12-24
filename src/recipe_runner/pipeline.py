"""The conversion steps, shared by the plain commands, reflow and the pool.

    weights -> plan -> write (batches of tasks) -> finalize (check + tree)

A task is grid-doctor's unit: ``task_steps`` time steps of one group, all
levels. A batch is a list of tasks one job writes in turn.
"""

from __future__ import annotations

import json
import logging
import math
import os
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any

from recipe_tools.recipe import FX

from . import download
from .healpix import layout, stretch, weights
from .settings import CHUNK_TIME, LEVEL_NAME, NETCDF_LOCK, SHARD_MIB, Target
from .store import Group, SourceFile, Store

if TYPE_CHECKING:
    import numpy as np
    import xarray as xr

logger = logging.getLogger(__name__)

# a raw file shared with more neighbouring tasks than this is kept
NEIGHBOURS = 64


def fx_group(level: int) -> Group:
    """Return the fixed-field group of a store with finest level *level*."""
    return Group(FX, level)


# ---------------------------------------------------------------------------
# Source data
# ---------------------------------------------------------------------------


def fetch_files(store: Store, files: list[SourceFile]) -> list[Path]:
    """Download *files* into the raw cache in parallel (kept files are reused).

    Files not on the server are skipped; local files are read in place. Returns
    the paths in the order of *files*.
    """

    def get(f: SourceFile) -> Path | None:
        if f.local:
            return Path(f.url) if Path(f.url).exists() else None
        return download.fetch(f.url, store.raw / f.path, store.auth)

    threads = min(store.download_threads, max(1, len(files)))
    with ThreadPoolExecutor(threads) as pool:
        paths = list(pool.map(get, files))
    return [p for p in paths if p is not None]


def load(
    store: Store, group: Group, times: np.ndarray
) -> tuple[xr.Dataset, list[SourceFile]]:
    """Return the source data at *times* (lazy); steps without a file are NaN."""
    import numpy as np
    import xarray as xr

    files = store.files(group, times)
    paths = fetch_files(store, files)
    if not paths:
        # A gap in the archive: the structure from the group's first file, all NaN.
        first = store.times(group)[:1]
        ref = store.open(group, fetch_files(store, store.files(group, first)), first)
        logger.warning(
            "%s %s: no files for %s .. %s: writing NaN",
            store.name,
            group.name,
            times[0],
            times[-1],
        )
        nan = xr.full_like(ref.isel(time=[0] * len(times)), np.nan)
        return nan.assign_coords(time=times), files
    ds = store.open(group, paths, times)
    if ds.indexes["time"].has_duplicates:
        raise ValueError(
            f"{store.name} {group.name}: duplicate time steps in {paths[0]}"
        )
    missing = np.setdiff1d(times, ds["time"].values)
    if missing.size:
        logger.warning(
            "%s %s: %d of %d time steps missing (NaN), first %s",
            store.name,
            group.name,
            missing.size,
            times.size,
            missing[0],
        )
    return ds.reindex(time=times), files


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------


def compute_weights(
    store: Store, groups: list[str], cache: str, nproc: int
) -> dict[str, str]:
    """Weight file per group (from the group's first time step)."""
    out = {}
    for name in groups:
        group = store.groups[name]
        sample, _ = load(store, group, store.times(group)[:1])
        out[name] = weights(store, group, sample, cache, nproc)
    return out


def _attrs(store: Store, group: Group) -> Callable[[int], dict[str, Any]]:
    return lambda level: store.store_attrs(group, level)


def plan(
    store: Store,
    target: Target,
    weight_files: dict[str, str],
    groups: list[str],
    start: str | None = None,
    days: float | None = None,
    overwrite: bool = False,
    shard_mib: int = SHARD_MIB,
    write_from: str | None = None,
    write_until: str | None = None,
) -> list[Any]:
    """Create the empty stores of *groups* and return their tasks.

    Run again with the same options to resume; other options (more days) need
    *overwrite*. *write_from* / *write_until*: return only tasks starting at or
    after / before this time (the store keeps the full axis; run again without
    them to fill the rest).
    """
    import grid_doctor as gd
    import numpy as np
    import pandas as pd
    from grid_doctor.io import StoreExistsError

    tasks: list[Any] = []
    for name in groups:
        group = store.groups[name]
        times = store.times(group, start, days)
        tmpl = times[:CHUNK_TIME]
        if store.template_start and start is None:
            tmpl = store.times(group, store.template_start, None)[:CHUNK_TIME]
        first, _ = load(store, group, tmpl)
        pyramid, encoding = layout(
            group,
            _attrs(store, group),
            store.pyramid(group, first, weight_files[name]),
            shard_mib,
            "chunk",
            keepbits=store.keepbits,
            shard_steps=_shard_steps(store, len(times)),
            keepbits_default=store.keepbits_default,
        )
        static = static_vars(pyramid[max(pyramid)])
        if static:  # fixed fields go to fx/point once, not into the time groups
            write_fx(store, target, group.level, pyramid, encoding, static, overwrite)
            pyramid = {lvl: ds.drop_vars(static) for lvl, ds in pyramid.items()}
            encoding = {
                lvl: {v: e for v, e in enc.items() if v not in static}
                for lvl, enc in encoding.items()
            }
        finest = pyramid[max(pyramid)]
        store.var_counts[name] = var_count(finest)
        try:
            manifest = gd.init_pyramid_store(
                stretch(pyramid, times),
                target.join(name),
                target.s3_options,
                zarr_format=3,
                encoding=encoding,
                split={"time": store.task_steps},
                if_exists="overwrite" if overwrite else "resume",
                level_name=LEVEL_NAME,
                materialise=[],
            )
        except StoreExistsError as error:
            raise StoreExistsError(
                f"{target.join(name)} was planned for other data (e.g. another "
                f"--days). Use --overwrite to start it again.\n\nDetails: {error}"
            ) from None
        enc = encoding[max(encoding)]
        check = store.check_vars(group)
        logger.info(
            "%s %s: %d steps (%s .. %s), %d tasks, chunks %s, shards %s at level %d",
            store.name,
            name,
            len(times),
            times[0],
            times[-1],
            len(manifest.tasks),
            enc[check[0]]["chunks"] if check else "",
            enc[check[0]]["shards"] if check else "",
            group.level,
        )
        todo = manifest.tasks
        if write_from or write_until:
            t0 = np.datetime64(pd.Timestamp(write_from or times[0]), "ns")
            t1 = np.datetime64(pd.Timestamp(write_until), "ns") if write_until else None
            todo = [
                t
                for t in todo
                if times[t.slices["time"]][0] >= t0
                and (t1 is None or times[t.slices["time"]][0] < t1)
            ]
            logger.info(
                "%s %s: %d of %d tasks in [%s, %s)",
                store.name,
                name,
                len(todo),
                len(manifest.tasks),
                write_from or "start",
                write_until or "end",
            )
        tasks.extend(todo)
    write_datatree(store, target, groups)  # partial stores open as a tree
    return tasks


def var_count(ds: xr.Dataset) -> int:
    """Time-dependent variables of *ds*, each level of an extra dimension counted."""
    n = 0
    for var in ds.data_vars.values():
        if "time" in var.dims:
            n += math.prod(
                int(s) for d, s in var.sizes.items() if d not in ("time", "cell")
            )
    return max(n, 1)


def _shard_steps(store: Store, steps: int) -> Callable[[int], int] | None:
    """Time steps per shard, capped at the axis (short test axes).

    A multiple of CHUNK_TIME, or None (one chunk per shard) for axes shorter
    than a chunk.
    """
    cap = steps // CHUNK_TIME * CHUNK_TIME
    if cap < CHUNK_TIME:
        return None
    return lambda level: max(CHUNK_TIME, min(store.shard_steps(level), cap))


def write_fx(
    store: Store,
    target: Target,
    level: int,
    pyramid: dict[int, xr.Dataset],
    encoding: dict[int, dict[str, dict[str, Any]]],
    names: list[str],
    overwrite: bool,
) -> None:
    """Write the fixed fields of every level into ``fx/point/level_NN``, lossless."""
    fx = fx_group(level)
    keep = ("chunks", "shards", "dtype", "compressors")
    for lvl, ds in pyramid.items():
        if not overwrite and _has_vars(target, LEVEL_NAME.format(level=lvl), names):
            continue
        out = ds[names].drop_vars("time", errors="ignore").load()
        out.attrs = store.store_attrs(fx, lvl)
        for name in names:
            out[name].attrs["cell_methods"] = fx.cell_methods
        enc = {
            v: {k: e for k, e in encoding[lvl][v].items() if k in keep} for v in names
        }
        out.to_zarr(
            target.zarr_store(FX, LEVEL_NAME.format(level=lvl)),
            mode="w",
            zarr_format=3,
            consolidated=False,
            encoding=enc,
        )
    logger.info(
        "%s: fixed fields %s written to %s (levels %d..%d)",
        store.name,
        ", ".join(names),
        FX,
        min(pyramid),
        level,
    )


def _has_vars(target: Target, level_name: str, names: list[str]) -> bool:
    import zarr

    try:
        group = zarr.open_group(
            target.zarr_store(FX, level_name), mode="r", zarr_format=3
        )
    except Exception:  # noqa: BLE001
        return False
    return all(n in group for n in names)


def static_vars(ds: xr.Dataset) -> list[str]:
    """Return the variables without a time dimension (heights, masks)."""
    return [str(name) for name, var in ds.data_vars.items() if "time" not in var.dims]


def batches(tasks: list[Any], max_jobs: int) -> list[list[Any]]:
    """Split *tasks* into about *max_jobs* batches of consecutive tasks of one group."""
    size = max(1, math.ceil(len(tasks) / max_jobs))
    by_group: dict[str, list[Any]] = {}
    for task in tasks:
        by_group.setdefault(task.path, []).append(task)
    return [
        ts[i : i + size] for ts in by_group.values() for i in range(0, len(ts), size)
    ]


def group_of(store: Store, target: Target, task: Any) -> Group:
    """Return the group a task belongs to."""
    return store.groups[str(task.path)[len(target.url) :].strip("/")]


def store_times(target: Target, group: Group) -> np.ndarray:
    """Return the time axis as written by the plan step (finest level)."""
    import xarray as xr

    url = target.join(group.name, LEVEL_NAME.format(level=group.level))
    with xr.open_zarr(url, storage_options=target.s3_options, consolidated=False) as ds:
        values: np.ndarray = ds["time"].values
        return values


def write_tasks(
    store: Store,
    target: Target,
    weight_files: dict[str, str],
    tasks: list[Any],
    backend: str = "numba",
    shard_mib: int = SHARD_MIB,
    threads: int = 8,
    keep_raw: bool = True,
) -> None:
    """Write *tasks* (``task_workers`` at a time); done tasks are skipped (resume).

    With ``task_processes`` > 1 (env ``RECIPES_TASK_PROCESSES``) the tasks are
    split into that many contiguous parts, each written by its own process.
    """
    import dask
    import grid_doctor as gd

    procs = int(os.environ.get("RECIPES_TASK_PROCESSES", store.task_processes))
    if procs > 1 and len(tasks) > 1:
        import multiprocessing

        size = math.ceil(len(tasks) / procs)
        parts = [tasks[i : i + size] for i in range(0, len(tasks), size)]
        logger.info("%d tasks in %d processes", len(tasks), len(parts))
        ctx = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(len(parts), mp_context=ctx) as pool:
            futures = [
                pool.submit(
                    _write_part,
                    store,
                    target.url,
                    weight_files,
                    part,
                    backend,
                    shard_mib,
                    max(1, threads // len(parts)),
                    keep_raw,
                )
                for part in parts
            ]
            for future in futures:
                future.result()
        return
    dask.config.set(
        scheduler="threads", num_workers=1 if backend == "cupy" else threads
    )
    workers = int(os.environ.get("RECIPES_TASK_WORKERS", store.task_workers))
    axes: dict[str, np.ndarray] = {}
    for task in tasks:
        name = group_of(store, target, task).name
        if name not in axes:
            axes[name] = store_times(target, store.groups[name])

    def one(task: Any) -> tuple[Any, list[SourceFile]] | None:
        group = group_of(store, target, task)
        if gd.is_task_done(task, target.s3_options):
            logger.info("%s %s: done already", group.name, task.task_id)
            return None
        times = axes[group.name][task.slices["time"]]
        logger.info("%s %s: %s .. %s", group.name, task.task_id, times[0], times[-1])
        if workers > 1:
            # downloads in parallel; netCDF-C/HDF5 are not thread-safe: open and
            # read under one lock, into memory, so the remap below never touches files
            fetch_files(store, store.files(group, times))
            with NETCDF_LOCK:
                source, files = load(store, group, times)
                source = source.load()
        else:
            source, files = load(store, group, times)
        source = source.drop_vars(static_vars(source))  # written by the plan
        if workers > 1 and store.pyramid_reads_files:
            with NETCDF_LOCK:  # the weight file is netCDF too
                lazy = store.pyramid(group, source, weight_files[group.name], backend)
        else:
            lazy = store.pyramid(group, source, weight_files[group.name], backend)
        pyramid, _ = layout(
            group,
            _attrs(store, group),
            lazy,
            shard_mib,
            "shard",
            keepbits=store.keepbits,
            shard_steps=store.shard_steps,
            keepbits_default=store.keepbits_default,
        )
        gd.write_pyramid_task(pyramid, task, target.s3_options)
        return task, files

    if workers > 1:
        logger.info("%d tasks, %d at a time", len(tasks), workers)
        with ThreadPoolExecutor(workers) as threads_pool:
            results = list(threads_pool.map(one, tasks))
    else:
        results = [one(task) for task in tasks]
    written = [r for r in results if r is not None]
    if not keep_raw and written:
        removed = remove_raw(store, target, tasks, written)
        logger.info("%s: %d raw files removed", store.name, removed)


def _write_part(
    store: Store,
    url: str,
    weight_files: dict[str, str],
    tasks: list[Any],
    backend: str,
    shard_mib: int,
    threads: int,
    keep_raw: bool,
) -> None:
    """One process of ``write_tasks`` (spawned: imports and logging set up again)."""
    os.environ["RECIPES_TASK_PROCESSES"] = "1"
    from .settings import setup_logging

    setup_logging()
    write_tasks(
        store, Target(url), weight_files, tasks, backend, shard_mib, threads, keep_raw
    )


def remove_raw(
    store: Store,
    target: Target,
    tasks: list[Any],
    written: list[tuple[Any, list[SourceFile]]],
) -> int:
    """Delete downloaded files that no task still needs.

    A file goes when every task that reads it is done: the tasks of the batch
    *tasks* (consecutive tasks; *written* are the ones written now, with their
    files) and the neighbouring tasks of the same group that list it too. Files
    are sorted by time, so they are next to each other. Files shared with more
    than NEIGHBOURS tasks on one side, and local files, are kept.
    """
    import grid_doctor as gd

    removed = 0
    by_group: dict[str, list[tuple[Any, list[SourceFile]]]] = {}
    for task, files in written:
        by_group.setdefault(group_of(store, target, task).name, []).append(
            (task, files)
        )
    for name, items in by_group.items():
        group = store.groups[name]
        candidates = {f for _, files in items for f in files if not f.local}
        if not candidates:
            continue
        manifest = gd.load_manifest(target.join(name), target.s3_options)
        order = sorted(manifest.tasks, key=lambda t: t.slices["time"].start)
        ids = [t.task_id for t in order]
        batch = {t.task_id for t in tasks if group_of(store, target, t).name == name}
        mine = sorted(ids.index(task_id) for task_id in batch)
        if mine[-1] - mine[0] + 1 != len(mine):
            continue  # not consecutive: leave the files for a later batch
        times = store_times(target, group)
        keep: set[SourceFile] = set()
        for step, begin in ((-1, mine[0] - 1), (1, mine[-1] + 1)):
            shared = set(candidates)
            index = begin
            for _ in range(NEIGHBOURS):
                if not shared or not 0 <= index < len(order):
                    shared = set()  # no task further out needs them
                    break
                task = order[index]
                used = shared & set(store.files(group, times[task.slices["time"]]))
                if used and not gd.is_task_done(task, target.s3_options):
                    keep |= used
                shared = used
                index += step
            keep |= shared  # still shared after NEIGHBOURS tasks: keep
        for f in candidates - keep:
            (store.raw / f.path).unlink(missing_ok=True)
            removed += 1
    return removed


def finalize(
    store: Store, target: Target, groups: list[str], skip_means: bool = False
) -> str:
    """All tasks written? Global means of the first step right? Then the tree.

    Run it once per store after every run that fills it (all groups).
    *skip_means*: no source comparison (already checked, e.g. after a move).
    """
    import grid_doctor as gd
    import xarray as xr

    lines = []
    for name in groups:
        relocate_manifest(target, name)
        report = gd.check_pyramid_store(target.join(name), target.s3_options)
        report.raise_if_incomplete()
        lines.append(f"{name}: {report.summary()}")
    for name in [] if skip_means else groups:
        group = store.groups[name]
        times = store_times(target, group)[:1]
        source, _ = load(store, group, times)
        source = source.isel(time=0).load()
        for var in store.check_vars(group):
            field = source[var]
            area = store.area(group, source).where(field.notnull())
            expected = float((field * area).sum() / area.sum())
            spread = float(field.std())
            worst = 0.0
            for level in range(store.min_level, group.level + 1):
                url = target.join(name, LEVEL_NAME.format(level=level))
                with xr.open_zarr(
                    url, storage_options=target.s3_options, consolidated=False
                ) as ds:
                    stored = float(ds[var].isel(time=0).mean(skipna=True))
                worst = max(worst, abs(stored - expected) / spread)
            lines.append(
                f"{name} {var}: source mean {expected:.6g}, largest level "
                f"difference {worst:.2%} of the std"
            )
            if worst > 0.01:
                raise ValueError(lines[-1])
    write_datatree(store, target, groups)
    lines.append(f"{target.url}: tree written, metadata consolidated")
    summary = "\n".join(lines)
    logger.info("\n%s", summary)
    return summary


def relocate_manifest(target: Target, name: str) -> None:
    """After a move (server-side copy) the manifest still names the old path: fix it."""
    url = target.join(name, "_grid_doctor", "manifest.json")
    if target.is_s3:
        import s3fs

        fs = s3fs.S3FileSystem(**(target.s3_options or {}))
        key = url.removeprefix("s3://")
        if not fs.exists(key):
            return
        manifest = json.loads(fs.cat(key))
        if manifest.get("path") != target.join(name):
            manifest["path"] = target.join(name)
            fs.pipe(key, json.dumps(manifest, indent=2).encode())
            logger.info("%s: manifest path set to %s", name, manifest["path"])
    else:
        path = Path(url)
        if path.exists():
            manifest = json.loads(path.read_text())
            if manifest.get("path") != target.join(name):
                manifest["path"] = target.join(name)
                path.write_text(json.dumps(manifest, indent=2))


def write_datatree(store: Store, target: Target, groups: list[str]) -> None:
    """Level and group attributes, multiscales, root attrs, consolidated metadata."""
    import grid_doctor as gd
    import zarr

    for name in groups:
        group = store.groups[name]
        for level in range(store.min_level, group.level + 1):
            level_group = zarr.open_group(
                target.zarr_store(name, LEVEL_NAME.format(level=level)),
                mode="r+",
                zarr_format=3,
            )
            level_group.attrs.update(store.store_attrs(group, level))
        gd.write_pyramid_group(
            target.join(name),
            target.s3_options,
            attributes=store.store_attrs(group),
            consolidate=False,
        )
        above = {
            k: v for k, v in store.store_attrs(group).items() if k != "time_aggregation"
        }
        zarr.open_group(
            target.zarr_store(group.path), mode="a", zarr_format=3
        ).attrs.update(above)
    write_fx_datatree(store, target)
    root = zarr.open_group(target.zarr_store(), mode="a", zarr_format=3)
    root.attrs.update(store.store_attrs())
    zarr.consolidate_metadata(target.zarr_store(), zarr_format=3)


def write_fx_datatree(store: Store, target: Target) -> None:
    """Attributes and multiscales of fx/point, if the store has fixed fields."""
    import xarray as xr
    import zarr
    from grid_doctor.metadata import PyramidMetadata

    levels = []
    for level in range(13, -1, -1):
        try:
            zarr.open_group(
                target.zarr_store(FX, LEVEL_NAME.format(level=level)),
                mode="r",
                zarr_format=3,
            )
            levels.append(level)
        except Exception:  # noqa: BLE001, S112
            continue
    if not levels:
        return
    fx = fx_group(max(levels))
    # as gd.write_pyramid_group, which needs a manifest (fx levels come from to_zarr)
    names = {level: LEVEL_NAME.format(level=level) for level in levels}
    opened = {
        level: xr.open_zarr(
            target.zarr_store(FX, name),
            zarr_format=3,
            chunks=None,
            consolidated=False,
            decode_times=False,
        )
        for level, name in names.items()
    }
    metadata = PyramidMetadata.from_pyramid(opened, assets=names)
    zarr.open_group(target.zarr_store(FX), mode="a", zarr_format=3).attrs.put(
        {**store.store_attrs(fx), **metadata.to_attrs()}
    )
    zarr.open_group(target.zarr_store("fx"), mode="a", zarr_format=3).attrs.update(
        {k: v for k, v in store.store_attrs(fx).items() if k != "time_aggregation"}
    )
