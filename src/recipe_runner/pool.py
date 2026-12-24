"""A shared pool of write batches for many stores, without reflow.

    recipes run pool-plan  <run> <recipe> [--store PATTERN ...]
        plan every store (parallel processes), write <run>/plans/*.pkl and the
        batch list <run>/batches.pkl
    recipes run pool-work  <run>
        claim batches (atomic mkdir <run>/claims/<key>) and write them until none
        is left or --stop-after minutes have passed
    recipes run pool-status <run>
        batches done / claimed / failed, variable-steps done

Any number of workers (Slurm array elements, a team node) share one run dir.
Done tasks are skipped by grid-doctor (completion markers), so a failed batch
can be released and written again (``pool-work --retry-failed``). A batch is
consecutive tasks of one group with about ``BATCH_VAR_STEPS`` variable-steps;
the processes of a batch are sized to the node's memory. ``touch <run>/STOP``
retires the workers after their current batch.
"""

from __future__ import annotations

import logging
import math
import os
import pickle  # noqa: S403  (our own run dir)
import time
import traceback
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import pipeline
from .settings import SHARD_MIB, Target, setup_logging
from .store import Store

logger = logging.getLogger(__name__)

BATCH_VAR_STEPS = int(os.environ.get("RECIPES_BATCH_VAR_STEPS", 600_000))
MIB_PER_VAR_STEP = 5.5  # measured: 128-step 1hr/point task, 50 vars, 32.9 GB RSS
BASE_GIB = 8.0  # per process besides the task (imports, weights, template, threads)


@dataclass(frozen=True)
class PoolBatch:
    """Consecutive tasks of one group of one store."""

    recipe: str
    store: str
    work: str
    target: str
    group: str
    weight_files: dict[str, str]
    tasks: tuple[Any, ...]
    var_steps: int  # variable-steps (levels of extra dimensions counted)


def _plan_one(
    recipe: str,
    path: str,
    work: str,
    root: str | None,
    run: str,
    weights_store: str,
    days: float | None = None,
) -> str:
    setup_logging()
    store = Store(recipe, path, work)
    tgt = Target.resolve(store.path, root, None)
    groups = list(store.groups)
    # one grid for all groups: weights from the first group only
    weights = pipeline.compute_weights(store, groups[:1], weights_store, 1)[groups[0]]
    weight_files = {g: weights for g in groups}
    out = []
    for gname in groups:
        tasks = pipeline.plan(store, tgt, weight_files, [gname], None, days)
        nvar = store.var_counts[gname]
        size = max(1, math.ceil(BATCH_VAR_STEPS / (nvar * store.task_steps)))
        for i in range(0, len(tasks), size):
            part = tuple(tasks[i : i + size])
            steps = sum(t.slices["time"].stop - t.slices["time"].start for t in part)
            out.append(
                PoolBatch(
                    str(store.folder),
                    store.path,
                    work,
                    tgt.url,
                    gname,
                    weight_files,
                    part,
                    steps * nvar,
                )
            )
    name = _plan_name_of(store.path)
    (Path(run) / "plans" / f"{name}.pkl").write_bytes(pickle.dumps(out))
    logger.info(
        "%s: %d batches, %d tasks, %.1fM var-steps",
        name,
        len(out),
        sum(len(b.tasks) for b in out),
        sum(b.var_steps for b in out) / 1e6,
    )
    return name


def plan(
    run: Path,
    recipe: str,
    paths: list[str],
    work: str,
    root: str | None,
    workers: int,
    weights_store: str,
    days: float | None = None,
) -> None:
    """Plan the stores *paths* of *recipe* and write the shared batch list."""
    import multiprocessing

    (run / "plans").mkdir(parents=True, exist_ok=True)
    names = {p: _plan_name_of(p) for p in paths}
    todo = [p for p in paths if not (run / "plans" / f"{names[p]}.pkl").exists()]
    logger.info(
        "planning %d stores (%d already planned), %d at a time",
        len(todo),
        len(paths) - len(todo),
        workers,
    )
    if todo:
        ctx = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(workers, mp_context=ctx) as pool:
            futures = [
                pool.submit(
                    _plan_one, recipe, p, work, root, str(run), weights_store, days
                )
                for p in todo
            ]
            for future in futures:
                try:
                    logger.info("planned %s", future.result())
                except Exception:  # noqa: BLE001  (one bad store must not stop the rest)
                    logger.error("plan failed:\n%s", traceback.format_exc())
    batches: list[PoolBatch] = []
    for plan_file in sorted((run / "plans").glob("*.pkl")):
        batches.extend(pickle.loads(plan_file.read_bytes()))  # noqa: S301
    batches.sort(key=lambda b: -b.var_steps)  # large first: the tail is short batches
    tmp = run / "batches.pkl.tmp"
    tmp.write_bytes(pickle.dumps(batches))
    tmp.replace(run / "batches.pkl")  # atomic: workers may read it any time
    total = sum(b.var_steps for b in batches) / 1e6
    logger.info("%d batches, %.0fM var-steps", len(batches), total)


def _plan_name_of(path: str) -> str:
    return path.removesuffix(".zarr").replace("/", "__")


def _cgroup_limit() -> float | None:
    """Memory limit (bytes) of this job's cgroup (v2), None if there is none."""
    try:
        with open("/proc/self/cgroup") as f:
            path = next(
                line.split("::", 1)[1].strip() for line in f if line.startswith("0::")
            )
    except (OSError, StopIteration):
        return None
    limits = []
    while path not in ("", "/"):
        try:
            value = Path(f"/sys/fs/cgroup{path}/memory.max").read_text().strip()
            if value != "max":
                limits.append(float(value))
        except OSError:
            pass
        path = path.rsplit("/", 1)[0]
    return min(limits) if limits else None


def _mem_gib() -> float:
    """Memory for the batch processes: 85 % of the node or of the job's cgroup.

    Slurm jobs without --mem may get a cgroup smaller than the node.
    """
    if os.environ.get("RECIPES_MEM_GB"):
        return float(os.environ["RECIPES_MEM_GB"])
    total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    limit = _cgroup_limit()
    return min(total, limit or total) / 2**30 * 0.85


def processes(batch: PoolBatch, task_steps: int, cap: int) -> int:
    """Return the number of processes for *batch* that fit into memory."""
    steps = sum(t.slices["time"].stop - t.slices["time"].start for t in batch.tasks)
    per_task = batch.var_steps / max(1, steps)
    need = per_task * task_steps * MIB_PER_VAR_STEP / 1024 + BASE_GIB
    return max(1, min(cap, len(batch.tasks), int(_mem_gib() // need)))


def batch_key(batch: PoolBatch) -> str:
    """Stable name of a batch (the list is rewritten when more stores are planned)."""
    store = _plan_name_of(batch.store)
    return f"{store}__{batch.group.replace('/', '-')}__{batch.tasks[0].task_id}"


def _load(run: Path) -> tuple[float, list[PoolBatch]]:
    path = run / "batches.pkl"
    for _ in range(30):  # a writer may be replacing it
        try:
            mtime = path.stat().st_mtime
            batches: list[PoolBatch] = pickle.loads(path.read_bytes())  # noqa: S301
            return mtime, batches
        except (EOFError, pickle.UnpicklingError, FileNotFoundError):
            time.sleep(10)
    raise RuntimeError(f"cannot read {path}")


def work(
    run: Path, stop_after: float, cap: int, cores: int, retry_failed: bool = False
) -> None:
    """Claim and write batches until none is left."""
    for d in ("claims", "done", "failed"):
        (run / d).mkdir(exist_ok=True)
    host = os.uname().nodename + "-" + os.environ.get("SLURM_JOB_ID", str(os.getpid()))
    t0 = time.time()
    if retry_failed:
        for f in (run / "failed").iterdir():
            claim = run / "claims" / f.name
            if claim.exists():
                for x in claim.iterdir():
                    x.unlink()
                claim.rmdir()
            f.unlink()
    mtime, batches = _load(run)
    while True:
        if (time.time() - t0) / 60 > stop_after:
            logger.info("%s: stop after %.0f min", host, stop_after)
            return
        if (run / "STOP").exists():
            logger.info("%s: STOP file", host)
            return
        if (run / "batches.pkl").stat().st_mtime != mtime:  # more stores planned
            mtime, batches = _load(run)
        claimed = {p.name for p in (run / "claims").iterdir()}
        todo = [b for b in batches if batch_key(b) not in claimed]
        if not todo:
            logger.info("%s: no batch left", host)
            return
        batch = todo[0]
        key = batch_key(batch)
        try:
            (run / "claims" / key).mkdir()
        except FileExistsError:
            continue
        (run / "claims" / key / host).touch()
        store = Store(batch.recipe, batch.store, batch.work)
        procs = processes(batch, store.task_steps, cap)
        os.environ["RECIPES_TASK_PROCESSES"] = str(procs)
        logger.info(
            "%s: batch %s (%d tasks, %.2fM var-steps) with %d processes (%.0f GiB)",
            host,
            key,
            len(batch.tasks),
            batch.var_steps / 1e6,
            procs,
            _mem_gib(),
        )
        started = time.time()
        try:
            pipeline.write_tasks(
                store,
                Target(batch.target),
                batch.weight_files,
                list(batch.tasks),
                "numba",
                SHARD_MIB,
                max(4, cores // procs),
                True,
            )
        except Exception:  # noqa: BLE001
            (run / "failed" / key).write_text(f"{host}\n{traceback.format_exc()}")
            logger.error("%s: batch %s failed:\n%s", host, key, traceback.format_exc())
            continue
        took = time.time() - started
        (run / "done" / key).write_text(f"{host} {took:.0f} s {batch.var_steps}\n")
        logger.info(
            "%s: batch %s done in %.0f s (%.0f var-steps/s)",
            host,
            key,
            took,
            batch.var_steps / max(1.0, took),
        )


def status(run: Path) -> str:
    """One line: batches done, running, failed, open; variable-steps done."""
    _, batches = _load(run)

    def names(d: str) -> set[str]:
        return {p.name for p in (run / d).iterdir()} if (run / d).exists() else set()

    done, claimed, failed = names("done"), names("claims"), names("failed")
    by_key = {batch_key(b): b for b in batches}
    total = sum(b.var_steps for b in batches)
    vs = sum(by_key[k].var_steps for k in done if k in by_key)
    running = claimed - done - failed
    stores = len({b.store for b in batches})
    return (
        f"{stores} stores, batches {len(batches)}: done {len(done)}, running "
        f"{len(running)}, failed {len(failed)}, open {len(set(by_key) - claimed)}; "
        f"var-steps {vs / 1e6:.0f}M of {total / 1e6:.0f}M "
        f"({100 * vs / max(total, 1):.1f} %)"
    )
