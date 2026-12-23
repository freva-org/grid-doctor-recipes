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
| `data_type` | `observations`, `reanalysis` or `model` |
| `level_type` | `2d`, `ml` (model levels), `pl` (pressure levels), or a list |
| `bbox` | four floats: lon min, lon max, lat min, lat max |
| `ensemble` | model runs only |
| `driving_model`, `rcm_name`, `rcm_version` | regional runs only |

All other attributes in the store follow from these fields.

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

> **Not decided yet:** the program that calls these functions and writes the
> store is not part of this repository. Until it is, the two functions are a
> proposal.
