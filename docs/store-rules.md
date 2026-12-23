# Store rules

A store is one Zarr v3 tree with one dataset in it. All stores look alike, so a
program that can read one can read all of them.

## Path

| Kind | Path |
|---|---|
| `observations` | `observations/<realm>/gridded/satellite/<institute>/<product>/<store>` |
| `reanalysis` | `reanalysis/<realm>/<institute>/<product>/<store>` |
| `regional` | `regional/<realm>/<project>/<domain>/<experiment>/<store>` |
| `global` | `global/<realm>/<project>/<experiment>/<store>` |

Only lowercase letters, digits and hyphens. The realm is what the store holds,
not how the model ran:

- `atmos`: with the land model that ran with it
- `ocean`: with its sea ice
- `land`, `seaice`: products about only that
- `coupled`: atmosphere and ocean in one store

## Name and version

```
<product>[-<variant>]-<source version>-wp<N>.zarr
gpm-imerg-final-v07b-wp1.zarr
```

There are two versions, and they are independent:

- **Source version** (`v07b`): from the provider. A new one is a new store and
  starts at `wp1`.
- **`wpN`** (Waterpark conversion N): ours.

| Change | What happens |
|---|---|
| new time steps at the end | same store, same `wp` |
| corrected values, unit or attribute | new store, next `wp` |
| other chunks, compression or groups | new store, next `wp` |
| a variable added | new store, next `wp` |
| a gap in the middle filled | new store, next `wp` |

Why so strict: people cite a store and expect the same numbers next year. And
parts of a store may move to tape, where a changed file and its tape copy would
no longer agree.

## Inside a store

```
<store>.zarr/
  1hr/mean/level_08 ... level_00
  mon/mean/level_08 ... level_00
  fx/point/level_08 ... level_00      fixed fields
```

- Frequencies: `15min`, `30min`, `1hr`, `3hr`, `6hr`, `day`, `mon`, `yr`, `fx`
- Methods: `point`, `mean`, `min`, `max`
- Coupled stores start with the realm: `ocean/day/mean/level_08`
- A published store ends at its last real time step. No empty steps at the end
  for later: filling them would change published values.

## The pyramid

| | |
|---|---|
| Grid | HEALPix, nested, on WGS 84 |
| Finest level | about one cell per source cell: `round(log2(58.6 / resolution_deg))` |
| Remapping | conservative |
| Coarser levels | mean of the 4 children, if at least 2 are valid; down to level 0 |
| Data | `float32`, NaN for missing, `(time, cell)` or `(time, lev, cell)` |
| Chunks | 16 time steps x 65536 cells |
| Shards | up to 32 MiB along `cell`, never along `time` |
| Compression | bit rounding (at least 7 bits kept), then zstd; fixed fields are not rounded |
