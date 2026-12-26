# The recipe format

## `recipe.toml`

`just check` finds missing fields, unknown fields and every `TODO` you left.
Start from [`template/recipe.toml`](../template/recipe.toml).

### `[recipe]`

| Field | Meaning |
|---|---|
| `name` | the folder name |
| `title` | one line |
| `status` | `draft`, `active` or `retired` |
| `maintainers` | GitHub names of the people to ask |

### `[source]`

| Field | Meaning |
|---|---|
| `description` | the source product with its version |
| `institution` | who produced it |
| `url` | where the files come from |
| `references` | the paper(s) |
| `citation` | how the provider wants to be cited |
| `doi` | optional |
| `resolution_deg` | grid spacing in degrees; not needed for in-situ data |

### `[licence]`

`spdx` (such as `CC-BY-4.0`, or `other`), `name`, `url` of the provider's terms,
and the `conditions` in one sentence.

### `[display]` (optional)

How the dataset looks on the website: its name, one or two sentences, and a
picture. Without it the website uses `title` and `description` from above.

| Field | Meaning |
|---|---|
| `title` | the name people know, `CMORPH` |
| `summary` | what it is, at most 300 characters |
| `docs` | the provider's page about it, `https://` |

#### `[display.picture]`

What `just card <name>` draws. Every field has a default, so try it without this
table first.

| Field | Meaning | Default |
|---|---|---|
| `variable` | what to show, or the two components of the wind: `["uas", "vas"]` | the first variable that is a map |
| `group` | e.g. `30min/mean` | the first group |
| `time` | UTC | the middle of the time range |
| `view` | `"globe"`, or `[lon min, lon max, lat min, lat max]` | a globe, or the `bbox` of a regional store |
| `centre` | `[lon, lat]` in the middle of the globe | `[0, 20]` |
| `style` | `rain`, `temperature`, `wind`, `sunlight`, `clouds` or `plain` | what fits the variable |
| `range` | values of the first and last colour, in the unit of the style: mm/h (mm/day for daily and longer steps), degrees Celsius, m/s, W/m2; `plain`: the unit of the data | the style's, else from the data |
| `store` | with several stores: the `name`, or `<experiment>/<name>` | the first |

### `[[store]]`

One block for each store. A model run or an ensemble member is a store of its
own.

| Field | Meaning |
|---|---|
| `kind` | `observations`, `reanalysis`, `regional` or `global` |
| `realm` | `atmos`, `ocean`, `land`, `seaice` or `coupled` |
| `form`, `platform` | observations only, see [the lists](store-rules.md#observations-form-and-platform) |
| other path fields | depend on `kind`, see [store rules](store-rules.md#path) |
| `name` | store name without `-wpN` |
| `wp` | number of our conversion, starts at 1 |
| `changes` | needed from `wp = 2`: why, e.g. `changes = { wp2 = "wrong unit in pr" }` |
| `groups` | list of `<frequency>/<method>`, e.g. `1hr/mean`; `irregular/point` for moving platforms |
| `finest_level` | HEALPix level, gridded data only. `just check` warns if it does not fit the resolution |
| `size_tb` | your estimate for all levels |
| `published` | set by the maintainers. From then on the store cannot change |

### `[store.facets]`

What people search for, written the way they know it: `NOAA-CPC`, not
`noaa-cpc`.

| Field | Meaning |
|---|---|
| `institute`, `model`, `experiment` | for observations, `model` is the product and `experiment` its version |
| `data_type` | optional: `observations`, `reanalysis` or `model`; without it, it follows from `kind` (regional and global runs: `model`) |
| `level_type` | `2d`, `ml` (model levels), `pl` (pressure levels), or a list |
| `bbox` | four floats: lon min, lon max, lat min, lat max |
| `ensemble` | model runs only |
| `driving_model`, `rcm_name`, `rcm_version`, `domain` | regional runs only (`domain` as CORDEX writes it, e.g. `CEU-3`) |

All other attributes in the store follow from these fields.

### How a recipe becomes a catalogue entry

You do not write a crawler config. The crawl in freva-org/waterpark finds the
stores in the buckets and applies the same
[rules](https://github.com/freva-org/waterpark/blob/main/catalogue/drs-dialect.toml) to all of them. One catalogue entry is one HEALPix level of one group
(`<store>/day/mean/level_06`). Its search facets come from three places:

| Facet (name in the databrowser) | Comes from | Example |
|---|---|---|
| `project` | always `waterpark` (the dialect) | `waterpark` |
| `data_type` ("collection") | `kind`, the first part of the path | `observations` |
| `product` | observations, reanalysis: `product`; global runs: `project`; regional runs: the first word of `name` | `cmorph`, `nukleus` |
| `realm` | `realm`, the second part of the path | `atmos` |
| `grid_id` ("resolution") | the level of the entry | `level_06` |
| `time_frequency` ("frequency"), `time_aggregation` ("statistic") | the group of the entry, `<frequency>/<method>` | `day`, `mean` |
| `variable`, `time`, `bbox` | the data in the store | `pr` |
| `institute` ("provider"), `model`, `experiment`, `ensemble`, ... | `[store.facets]` above | `NOAA-CPC` |

So for a regional run, start the store `name` with the name people know
(`nukleus-gerics-era5`). Names in quotes are those of the `waterpark` search
flavour, used by the databrowser page and by
`freva-client --flavour waterpark`.

### `[run]` (optional)

What the conversion program needs besides the description of the store. A
`[run]` table at the top level holds the options of all stores; a `[store.run]`
table in one `[[store]]` adds to them or replaces them for that store. Tables
(`time`, `keepbits`, ...) are merged key by key. A recipe without any `[run]`
is still a valid proposal; once there is one, every group of a gridded store
needs its time range.

| Field | Meaning |
|---|---|
| `levels` | per group: a coarser finest level than `finest_level`, e.g. for a daily product on a coarser grid |
| `time` | per group: first and last time step, e.g. `"30min/mean" = ["1998-01-01T00:00", "2025-12-31T23:30"]`. Not for `fx/point` |
| `provider` | short name of the provider in the statement that the store is derived data (`NOAA`, `NASA`) |
| `derived_note` | one more sentence for that statement, e.g. a source note the licence asks for |
| `attrs` | more global attributes, e.g. `download_note`; also replaces a derived one (`title`, `project`) |
| `check_vars` | per group: variables whose global mean the program compares with the source |
| `level_type` | per group, if it differs from the store's `level_type` facet |
| `keepbits` | per variable: mantissa bits kept by bit rounding, 7 to 23. Variables not listed stay lossless |
| `keepbits_default` | bits for time-dependent variables not in `keepbits` |
| `auth` | login for downloads: `earthdata` (`~/.netrc`) or `earthdata-token` |
| `download_threads` | parallel downloads per process (default 8); lower it for servers that refuse many connections |
| `host_limits` | per host: at most this many requests at once per process |
| `task_workers`, `task_processes` | write tasks at once per process (threads) and processes per job |
| `task_steps` | time steps per write task, a multiple of 16 (default 16) |
| `shard_steps`, `shard_steps_finest` | time steps per shard (default 16), and at the finest level; must divide `task_steps` |
| `template_start` | time of the steps the program reads to learn the structure, if the first steps are hard to get |
| `sparse_block_level` | regional stores: keep only the cells of the level-N blocks the domain touches, levels finest to N |

Never put keys, passwords or personal paths in `[run]`. Where the store is
written to and where downloads are kept is given when the program runs.

## `card.webp`

The picture on the website, 800 x 450 pixels. You do not make it by hand:

```bash
just card my-dataset
```

This opens one time step with your `files()` and `open_files()`, draws it and
prints the range of the values. So it also tests your recipe: if the map is
upside down, shifted or has the wrong unit, you see it. Look at it, change
`[display.picture]` until you like it, and commit the file.

Downloads go to a temporary folder; to keep them, set `WATERPARK_WORK`.
Coastlines are downloaded on first use; without a network they are left out.
Formats such as GRIB need their reader, as the recipe's README says:
`uv run --extra card --with cfgrib recipes card recipes/my-dataset`.

Once the store is converted, the team can draw it from there:
`just card my-dataset --from https://s3.waterpark.dkrz.de`.

## `recipe.py`

Two functions, nothing else is required:

```python
def files(group, start, end):
    """Source files for one group and time range, sorted by time."""


def open_files(paths, group):
    """The files as one xarray dataset, still on the source grid or at the stations."""
```

`open_files` returns

- CMIP variable names where they exist (`pr`, `tas`), otherwise the source name
  in lower case
- CF units as CMIP uses them: `kg m-2 s-1` for precipitation, `K`, `W m-2`, `%`
- `float32`, with missing values as NaN
- time stamps at the start of the interval for means
- `units`, `long_name`, `cell_methods` and `original_name` on each variable, and
  `standard_name` where one exists

`files` gets the group as text (`30min/mean`) and two `datetime`s; `start` is
included, `end` is not. It returns paths or URLs. URLs are downloaded into a
cache by the program; local paths are read in place and never deleted.
`open_files` gets the local paths as text.

### What the program passes, if you ask for it

The program that writes the store (`recipes run`, see
[run-recipe](../.claude/skills/run-recipe/SKILL.md)) looks at the names of the
arguments:

- `store`: both functions may take it. It is the `[[store]]` table, with the
  merged `[run]` options in `store["run"]`. Needed when one recipe has several
  stores, such as one per model run.
- `times`: `open_files` may take it, the time steps the program needs (a numpy
  `datetime64` array), to read only those from large files.

```python
def files(group, start, end, store=None): ...
def open_files(paths, group, times=None, store=None): ...
```

### Optional functions

| Function | When | Default |
|---|---|---|
| `grid(group, sample, fetch)` | the source grid is not plain `lat`/`lon`, e.g. an unstructured grid: return the dataset grid-doctor needs for the weights (cell centres and vertices) | the `lat` and `lon` coordinates of `sample` |
| `cell_area(group, sample, fetch)` | the cells of the source grid are not regular | cosine of the latitude |

`sample` is what `open_files` returned for the first time step. `fetch(url)`
downloads a file (a grid file, say) into the cache and returns its local path.

Variables without a time dimension (orography, land fraction, level heights)
that `open_files` returns go to `fx/point`, once. List `fx/point` in `groups`
if the store has them.

Caches of a recipe (file lists, indexes) go into the folder in the
environment variable `RECIPE_CACHE`, which the program sets.
