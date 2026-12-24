"""``recipes run``: convert a recipe in one process, check it, run a pool.

    recipes run files    recipes/cmorph-cdr --start 2010-01-01 --days 1
    recipes run convert  recipes/cmorph-cdr --root DIR --start 2010-01-01 --days 2
    recipes run finalize recipes/cmorph-cdr --root DIR
    recipes run show     recipes/cmorph-cdr --root DIR
    recipes run pool-plan RUN recipes/nukleus --store 'regional/*evaluation*'
    recipes run pool-work RUN
    recipes run pool-status RUN

Weights for large grids need MPI: run ``convert`` in a batch job, not on a
login node. For Slurm arrays use ``recipes-reflow`` (reflow).
"""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path

from .settings import SHARD_MIB, Target, setup_logging, work_dir
from .store import Store, select

logger = logging.getLogger("recipe_runner")


def _stores(args: argparse.Namespace, many: bool = False) -> list[Store]:
    paths = select(Path(args.recipe), args.store or [])
    if len(paths) > 1 and not many:
        raise SystemExit(
            f"{args.recipe}: {len(paths)} stores; choose one with --store "
            f"(e.g. {paths[0]})"
        )
    work = work_dir(args.work)
    return [Store(args.recipe, path, work) for path in paths]


def _groups(store: Store, names: str | None) -> list[str]:
    out = [g.strip() for g in (names or "").split(",") if g.strip()] or list(
        store.groups
    )
    unknown = set(out) - set(store.groups)
    if unknown:
        raise SystemExit(
            f"{store.name}: unknown groups {sorted(unknown)}; "
            f"known: {list(store.groups)}"
        )
    return out


def _target(store: Store, args: argparse.Namespace) -> Target:
    return Target.resolve(store.path, args.root, args.target)


def cmd_files(args: argparse.Namespace) -> None:
    """Print the source files of a time range."""
    for store in _stores(args, many=True):
        for name in _groups(store, args.groups):
            group = store.groups[name]
            files = store.files(group, store.times(group, args.start, args.days))
            print(f"{store.name} {name}: {len(files)} files")
            for f in files[: args.show]:
                print("   ", f.url)


def cmd_convert(args: argparse.Namespace) -> None:
    """Weights, plan, write and check in one process."""
    from . import pipeline

    (store,) = _stores(args)
    groups = _groups(store, args.groups)
    target = _target(store, args)
    logger.info("%s -> %s (groups %s)", store.name, target.url, groups)
    nproc = args.nproc or int(os.environ.get("SLURM_CPUS_ON_NODE", 4))
    weight_files = pipeline.compute_weights(store, groups, args.weights_store, nproc)
    tasks = pipeline.plan(
        store,
        target,
        weight_files,
        groups,
        args.start,
        args.days,
        args.overwrite,
        args.shard_mib,
    )
    pipeline.write_tasks(
        store,
        target,
        weight_files,
        tasks,
        args.backend,
        args.shard_mib,
        args.threads,
        not args.delete_raw,
    )
    print(pipeline.finalize(store, target, groups))


def cmd_finalize(args: argparse.Namespace) -> None:
    """Check every group of a store, write the tree, consolidate the metadata."""
    from . import pipeline

    for store in _stores(args, many=True):
        groups = _groups(store, args.groups)
        print(pipeline.finalize(store, _target(store, args), groups, args.skip_means))


def cmd_show(args: argparse.Namespace) -> None:
    """Open the tree and print the layout of every variable."""
    import xarray as xr

    (store,) = _stores(args)
    target = _target(store, args)
    tree = xr.open_datatree(
        target.url, engine="zarr", chunks=None, storage_options=target.s3_options
    )
    print(tree)
    for node in tree.subtree:
        for name, var in node.dataset.data_vars.items():
            enc = var.encoding
            print(
                f"{node.path}/{name}: {var.dtype} {dict(var.sizes)} "
                f"chunks {enc.get('chunks')} shards {enc.get('shards')}"
            )


def cmd_pool_plan(args: argparse.Namespace) -> None:
    """Plan many stores into one batch list."""
    from . import pool

    paths = select(Path(args.recipe), args.store or [])
    work = str(work_dir(args.work))
    pool.plan(
        Path(args.run),
        str(Path(args.recipe).resolve()),
        paths,
        work,
        args.root,
        args.workers,
        args.weights_store,
        args.days or None,
    )


def cmd_pool_work(args: argparse.Namespace) -> None:
    """Claim and write batches of a pool run."""
    from . import pool

    cores = args.cores or os.cpu_count() or 1
    pool.work(
        Path(args.run), args.stop_after, args.max_processes, cores, args.retry_failed
    )


def cmd_pool_status(args: argparse.Namespace) -> None:
    """Progress of a pool run."""
    from . import pool

    print(pool.status(Path(args.run)))


def add_commands(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``run`` subcommands to *sub*."""
    weights = os.environ.get("GRID_DOCTOR_WEIGHTS_STORE", "")

    def recipe(p: argparse.ArgumentParser, target: bool = True) -> None:
        p.add_argument("recipe", help="recipe folder, e.g. recipes/cmorph-cdr")
        p.add_argument(
            "--store",
            action="append",
            help="store name or path pattern (several allowed; default: all)",
        )
        p.add_argument("--groups", help="comma-separated groups (default: all)")
        p.add_argument(
            "--work", help="work dir: raw downloads, caches ($WATERPARK_WORK)"
        )
        if target:
            p.add_argument(
                "--root",
                help="root of the public paths: directory or s3://bucket[/prefix] "
                "(default $WATERPARK_ROOT, else s3://$WATERPARK_BUCKET)",
            )
            p.add_argument("--target", help="literal store path or s3 URL (tests)")

    p = sub.add_parser("files", help="source files for a time range")
    recipe(p, target=False)
    p.add_argument("--start")
    p.add_argument("--days", type=float)
    p.add_argument("--show", type=int, default=5)
    p.set_defaults(func=cmd_files)

    p = sub.add_parser("convert", help="weights, plan, write, check in one process")
    recipe(p)
    p.add_argument("--start", help="first time step (tests)")
    p.add_argument("--days", type=float, help="only this many days (tests)")
    p.add_argument("--overwrite", action="store_true", help="start the stores again")
    p.add_argument("--weights-store", default=weights)
    p.add_argument("--nproc", type=int, default=0, help="MPI ranks for the weights")
    p.add_argument("--threads", type=int, default=8, help="dask threads for writing")
    p.add_argument("--backend", default="numba")
    p.add_argument("--shard-mib", type=int, default=SHARD_MIB)
    p.add_argument("--delete-raw", action="store_true", help="delete downloads after")
    p.set_defaults(func=cmd_convert)

    p = sub.add_parser(
        "finalize",
        help="all groups of a store: completeness, global means, tree, consolidated "
        "metadata (once after all runs that fill a store)",
    )
    recipe(p)
    p.add_argument(
        "--skip-means", action="store_true", help="no source comparison (after a move)"
    )
    p.set_defaults(func=cmd_finalize)

    p = sub.add_parser("show", help="open the tree, print the layout")
    recipe(p)
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("pool-plan", help="plan many stores into a shared batch list")
    p.add_argument("run", help="run dir")
    recipe(p)
    p.add_argument("--workers", type=int, default=6, help="stores planned at once")
    p.add_argument("--weights-store", default=weights)
    p.add_argument("--days", type=float, default=0, help="only this many days (tests)")
    p.set_defaults(func=cmd_pool_plan)

    p = sub.add_parser("pool-work", help="claim and write batches until none is left")
    p.add_argument("run")
    p.add_argument("--stop-after", type=float, default=1e9, help="minutes")
    p.add_argument("--max-processes", type=int, default=16)
    p.add_argument("--cores", type=int, default=0)
    p.add_argument("--retry-failed", action="store_true")
    p.set_defaults(func=cmd_pool_work)

    p = sub.add_parser("pool-status", help="progress of a pool run")
    p.add_argument("run")
    p.set_defaults(func=cmd_pool_status)


def run(args: argparse.Namespace) -> int:
    """Run one ``recipes run`` subcommand."""
    setup_logging()
    args.func(args)
    return 0
