---
name: run-recipe
description: Convert a recipe into a HEALPix Zarr store with `recipes run` (grid-doctor, reflow or the pool runner on Slurm), test it step by step and check the result. Use for any test or production conversion, for size and time estimates, and for questions on chunks, shards, bit rounding or S3 writes.
---

# Run a recipe

Only the Waterpark team runs recipes into the hub. Never write to a bucket you
were not asked to write to, and ask before you overwrite a store.

## Environment (DKRZ Levante)

```bash
module use /work/ch1187/clint/Modules
module unload grid-doctor          # an older one may be loaded
module load grid-doctor/latest     # do not `module purge`: it drops the module path
export WATERPARK_WORK=<scratch dir>          # raw downloads and caches
export WATERPARK_BUCKET=<bucket>             # or WATERPARK_ROOT=s3://bucket/prefix or a directory
export WATERPARK_S3_ENDPOINT=https://s3.dkrz.cloud   # default
```

S3 credentials come from the environment or an AWS profile
(`WATERPARK_S3_PROFILE`). Earthdata: `~/.netrc` (`auth = "earthdata"`) or a token
(`auth = "earthdata-token"`, `EARTHDATA_TOKEN`). The `run` extra of this package
must be importable in that environment (`pip install -e .[run]` or
`uv run --extra run`).

## Commands

```bash
recipes run show     recipes/<name>              # stores, groups, levels, attributes
recipes run files    recipes/<name> --start 2010-01-01 --days 2
recipes run convert  recipes/<name> --target <test store> --start 2010-01-01 --days 2
recipes run finalize recipes/<name> --target <test store>
```

`--store` picks stores by name or path pattern, `--groups` groups. Larger runs:

- reflow (Slurm arrays): `recipes-reflow submit --run-dir RUN --recipe
  recipes/<name> ...`; `status`, `retry --task write`. Partition and account
  from `REFLOW_PARTITION` / `REFLOW_ACCOUNT`. `RECIPES_ARRAY_PARALLELISM` sets
  how many elements run at once.
- pool (when the queue for reflow's small jobs is slow, or the tasks are big):
  `recipes run pool-plan RUN recipes/<name>` (at most 6 workers, plans use a lot
  of memory), then Slurm array jobs running `recipes run pool-work RUN
  --stop-after <min>`, `recipes run pool-status RUN`. Jobs need `--mem=0`.

Submit again with the same options to resume; finished tasks are skipped.

## Test ladder

1. 2 days of each group into a test target. Check (below).
2. One month into a test target. Check again; measure time per task and
   store size.
3. Estimate the full run: tasks x time per task, size, raw download, number of
   S3 objects. Report the numbers before you start.
4. The full run, then `finalize` once for all groups.

## Checks

- `xr.open_datatree` over S3 opens the whole store; every group has
  `level_NN` down to `min_level`.
- Chunks 16 time steps x 4^8 cells (or the whole level if smaller); shards at
  most 32 MiB (`task_steps`/`shard_steps` for exceptions).
- Global mean per level within 1 % of the spatial standard deviation of the
  source (`check_vars`). Not for regional stores: there every parent cell must
  be the mean of its valid children.
- NaN outside the coverage of the source and nowhere else.
- Bit rounding: `keepbits` at least 7 (`bitround_keepbits` on each variable);
  fixed fields stay lossless.
- Attributes: licence, citation, facets and `grid_id` on every level.

## S3 pitfalls

- Few, large objects: one shard per task and level; small tasks mean millions
  of objects. Use larger `task_steps` for big regional stores.
- Write from the same region as the bucket; downloads and uploads compete for
  the node's network.
- Some buckets refuse `CreateBucket`: use tools that do not try to create it.
- Never delete or overwrite published stores; a change means a new `wp`.

## Report

Numbers for what was checked, the time and size measured, and what was not
tested.
