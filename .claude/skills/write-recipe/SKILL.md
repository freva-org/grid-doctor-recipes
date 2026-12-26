---
name: write-recipe
description: Write or change a recipe in recipes/ (recipe.toml, recipe.py, README.md, LICENSE-DATA.md) for a new or existing Waterpark dataset. Use when asked to add a dataset, port conversion code into a recipe, add a store or a group, or fix a recipe that fails `recipes check`.
---

# Write a recipe

Read first: [AGENTS.md](../../../AGENTS.md),
[docs/recipe-format.md](../../../docs/recipe-format.md),
[docs/store-rules.md](../../../docs/store-rules.md). If this file and those
disagree, they are right.

## Steps

1. Look at real source files: variables, units, time axis (start or end of the
   interval, calendar), missing values, grid, coverage. Write what you found in
   `README.md` with numbers. Do not guess from the dataset's name.
2. `cp -r template recipes/<name>` (or `just new <name>`).
3. `recipe.toml`: every field from the provider. Licence, citation and DOI only
   from the provider's own pages; leave `TODO` if you cannot find them.
   `wp = 1`, `published = false`, `status = "draft"`.
4. `recipe.py`: `files(group, start, end)` (start included, end not) returns
   URLs or local paths; `open_files(paths, group)` returns the source grid with
   CMIP names and units, float32, NaN for missing values, `time` at the start
   of the interval for means, and `units`, `long_name`, `original_name`,
   `standard_name` on each variable. Import heavy modules (xarray, numpy) inside
   the functions so `recipes check` stays light.
5. Only if needed: `store=` and `times=` keyword arguments, and the hooks
   `grid(group, sample, fetch)` and `cell_area(group, sample, fetch)` for
   unstructured grids. Caches go to `$RECIPE_CACHE`.
6. `[run]` table (optional, needed to run): `[run.time]` for every group but
   `fx/point`, `keepbits` (at least 7), `check_vars`, `levels` for a group on a
   coarser grid, `auth`, `host_limits`, `provider`, `derived_note`, `attrs`.
7. `[display]`: title, summary and docs from the provider's own pages, a picture
   with something to see. `just card <name>` draws `card.webp` from one time step.
   Look at it: orientation, coasts, unit and range of the printed values.
8. Check: `uv run recipes check`, then open a few time steps with your two
   functions and compare with the source (a few values, a mean, the time stamps).

## Examples to copy from

- `cmorph-cdr`: anonymous HTTP, two groups on different levels (`levels`).
- `gpm-imerg`: Earthdata login, mirrors per time range, `host_limits`.
- `ceres-syn1deg`: file names from a catalogue search cached in
  `$RECIPE_CACHE`, HDF4.
- `icon-dream-global`: GRIB on an unstructured grid (`grid`, `cell_area`),
  de-accumulation, daily extremes, fixed fields in `fx/point`.
- `nukleus`: many stores from one recipe (`store=`), local files read in place,
  `times=`, sparse regional stores (`sparse_block_level`).

## Easy to get wrong

- Precipitation is a rate (`kg m-2 s-1`): divide sums by the interval.
- Means accumulated since a forecast start must be de-averaged before use.
- Source time stamps at the end of the interval must move to the start.
- `bbox` needs floats; `name` has no `-wpN`.
- A published store never changes: add a new `[[store]]` with the next `wp`.
