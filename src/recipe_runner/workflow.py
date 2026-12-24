"""reflow workflow for one store: weights -> plan -> write (array) -> check.

    recipes-reflow submit --run-dir RUN --recipe recipes/cmorph-cdr --days 2 ...
    recipes-reflow status <run-id> --run-dir RUN
    recipes-reflow retry <run-id> --run-dir RUN --task write

Submit again with the same options to resume. Partition and account come from
reflow's config (``~/.config/reflow/config.toml``) or ``REFLOW_PARTITION`` /
``REFLOW_ACCOUNT``. ``--max-jobs`` caps the array (Slurm limits per user);
each element writes a batch of tasks in turn. ``RECIPES_ARRAY_PARALLELISM``
(default 20) sets how many elements run at once.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, TypeVar

from reflow import Param, Result, Workflow

from . import pipeline
from .settings import SHARD_MIB, Target, setup_logging, work_dir
from .store import Store, select

RESOURCES: dict[str, dict[str, Any]] = {
    "weights": {"cpus": 32, "mem": "200G", "time": "04:00:00"},
    "plan": {"cpus": 8, "mem": "64G", "time": "02:00:00"},
    "write": {
        "cpus": 32,
        "mem": "200G",
        "time": "02:00:00",
        "array_parallelism": int(os.environ.get("RECIPES_ARRAY_PARALLELISM", "20")),
    },
    "check": {"cpus": 8, "mem": "64G", "time": "01:00:00"},
}


@dataclass(frozen=True)
class Batch:
    """What one array element writes: consecutive tasks of one group."""

    recipe: str
    store: str
    work: str
    target: str
    tasks: tuple[Any, ...]


def batch_done(batch: Batch) -> bool:
    """Reflow verify hook: every task of the batch has its completion marker."""
    import grid_doctor as gd

    options = Target(batch.target).s3_options
    return all(gd.is_task_done(task, options) for task in batch.tasks)


RecipeArg = Annotated[str, Param(help="recipe folder, e.g. recipes/cmorph-cdr")]
StoreArg = Annotated[str, Param(help="store name or path pattern (needed if several)")]
Root = Annotated[str, Param(help="root of the public paths (default $WATERPARK_ROOT)")]
TargetArg = Annotated[str, Param(help="literal store path or s3 URL (tests)")]
Work = Annotated[str, Param(help="work dir: raw downloads, caches ($WATERPARK_WORK)")]
Groups = Annotated[str, Param(help="comma-separated groups (default: all)")]
Start = Annotated[str, Param(help="first time step to convert (tests)")]
Days = Annotated[float, Param(help="only this many days from --start (tests); 0 = all")]
Overwrite = Annotated[bool, Param(help="start the stores again (other days or layout)")]
ShardMib = Annotated[int, Param(help="largest shard in MiB")]
MaxJobs = Annotated[int, Param(help="at most this many array elements")]
WriteFrom = Annotated[str, Param(help="write only tasks from this time on")]
WriteUntil = Annotated[str, Param(help="write only tasks starting before this time")]
Backend = Annotated[str, Param(help="grid-doctor remap backend: numba or cupy")]
KeepRaw = Annotated[bool, Param(help="keep downloaded files after writing")]
WeightsStore = Annotated[str, Param(help="grid-doctor weights store")]


def _store(recipe: str, store: str, work: str) -> Store:
    from pathlib import Path

    paths = select(Path(recipe), [store] if store else [])
    if len(paths) != 1:
        raise SystemExit(
            f"{recipe}: {len(paths)} stores match; choose one with --store"
        )
    return Store(recipe, paths[0], work_dir(work or None))


def _groups(store: Store, groups: str) -> list[str]:
    names = [g.strip() for g in groups.split(",") if g.strip()] or list(store.groups)
    unknown = set(names) - set(store.groups)
    if unknown:
        raise ValueError(f"{store.name}: unknown groups {sorted(unknown)}")
    return names


def _target(store: Store, root: str, target: str) -> Target:
    return Target.resolve(store.path, root or None, target or None)


wf = Workflow("recipes")
F = TypeVar("F", bound=Callable[..., Any])


def job(**options: Any) -> Callable[[F], F]:
    """``wf.job`` with types (reflow's decorator keeps the function)."""
    decorator: Callable[[F], F] = wf.job(**options)
    return decorator


@job(name="weights", cache=False, **RESOURCES["weights"])
def weights_step(
    recipe: RecipeArg,
    store: StoreArg = "",
    groups: Groups = "",
    work: Work = "",
    weights_store: WeightsStore = os.environ.get("GRID_DOCTOR_WEIGHTS_STORE", ""),
) -> dict[str, str]:
    """Weights per group, computed once (the weights store is the cache)."""
    setup_logging()
    st = _store(recipe, store, work)
    cpus = int(RESOURCES["weights"]["cpus"])
    return pipeline.compute_weights(st, _groups(st, groups), weights_store, cpus)


@job(name="plan", cache=False, **RESOURCES["plan"])
def plan_step(
    weight_files: Annotated[dict[str, str], Result(step="weights")],
    recipe: RecipeArg,
    store: StoreArg = "",
    root: Root = "",
    target: TargetArg = "",
    groups: Groups = "",
    work: Work = "",
    start: Start = "",
    days: Days = 0,
    overwrite: Overwrite = False,
    shard_mib: ShardMib = SHARD_MIB,
    max_jobs: MaxJobs = 500,
    write_from: WriteFrom = "",
    write_until: WriteUntil = "",
) -> list[Batch]:
    """Empty stores and the batches of tasks."""
    setup_logging()
    st = _store(recipe, store, work)
    tgt = _target(st, root, target)
    tasks = pipeline.plan(
        st,
        tgt,
        weight_files,
        _groups(st, groups),
        start or None,
        days or None,
        overwrite,
        shard_mib,
        write_from or None,
        write_until or None,
    )
    out = [
        Batch(str(st.folder), st.path, str(st.work), tgt.url, tuple(b))
        for b in pipeline.batches(tasks, max_jobs)
    ]
    logging.getLogger("recipe_runner").info(
        "%d tasks in %d batches", len(tasks), len(out)
    )
    return out


@job(name="write", array=True, verify=batch_done, **RESOURCES["write"])
def write_step(
    batch: Annotated[Batch, Result(step="plan")],
    weight_files: Annotated[dict[str, str], Result(step="weights", broadcast=True)],
    backend: Backend = "numba",
    shard_mib: ShardMib = SHARD_MIB,
    keep_raw: KeepRaw = True,
) -> Batch:
    """One batch: download, convert and write its tasks in turn."""
    setup_logging()
    st = Store(batch.recipe, batch.store, batch.work)
    pipeline.write_tasks(
        st,
        Target(batch.target),
        weight_files,
        list(batch.tasks),
        backend,
        shard_mib,
        int(RESOURCES["write"]["cpus"]),
        keep_raw,
    )
    return batch


@job(name="check", cache=False, **RESOURCES["check"])
def check_step(
    done: Annotated[list[Batch], Result(step="write")],
    recipe: RecipeArg,
    store: StoreArg = "",
    root: Root = "",
    target: TargetArg = "",
    groups: Groups = "",
    work: Work = "",
) -> str:
    """Complete? Global means right? Then the tree and consolidated metadata."""
    setup_logging()
    st = _store(recipe, store, work)
    return pipeline.finalize(st, _target(st, root, target), _groups(st, groups))


def main() -> None:
    """Entry point ``recipes-reflow`` (reflow starts its workers with it too)."""
    raise SystemExit(wf.cli())
