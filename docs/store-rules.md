# Store rules

A store is one Zarr v3 tree with one dataset in it. There are two forms: gridded
data is a HEALPix pyramid, in-situ data is a set of points. All stores of one
form look alike, so a program that can read one can read all of them.

## Path

| Kind | Path |
|---|---|
| `observations` | `observations/<realm>/<form>/<platform>/<institute>/<product>/<store>` |
| `reanalysis` | `reanalysis/<realm>/<institute>/<product>/<store>` |
| `regional` | `regional/<realm>/<project>/<domain>/<experiment>/<store>` |
| `global` | `global/<realm>/<project>/<experiment>/<store>` |

Only lowercase letters, digits and hyphens. The realm is what the store holds,
not how the model ran:

- `atmos`: with the land model that ran with it
- `ocean`: with its sea ice
- `land`, `seaice`: products about only that
- `coupled`: atmosphere and ocean in one store

### Observations: form and platform

The form says what the data looks like, the platform what measured it.

**`gridded`**: values on a grid, stored as a HEALPix pyramid.

| Platform | For example |
|---|---|
| `satellite` | IMERG, CERES, CMORPH |
| `radar` | national radar composites such as RADOLAN |
| `in-situ` | grids made from stations or ships, such as GPCC, E-OBS, HadISST |
| `merged` | several of these together, such as GPCP |

**`in-situ`**: values where they were measured, not on a grid.

| Platform | For example |
|---|---|
| `station` | weather stations, rain gauges, river gauges, tide gauges, soil sensors |
| `tower` | weather masts and flux towers, with several heights |
| `profiler` | lidar, cloud radar or radiometer looking up from a fixed place |
| `radiosonde` | weather balloons, also dropsondes |
| `aircraft` | research and commercial aircraft, drones |
| `ship` | research vessels, ferries, also CTD and XBT taken from ships |
| `buoy` | drifting buoys |
| `mooring` | anchored buoys and instruments |
| `float` | profiling floats such as Argo |
| `glider` | underwater gliders |

- Reanalysis is not an observation, it has its own kind.
- A field campaign is not a platform. Use its name in the product, and one store
  for each platform.
- Something does not fit? Say so in the issue. We extend the list, please do not
  pick the nearest wrong one.

```
observations/atmos/gridded/satellite/noaa-cpc/cmorph/cmorph-cdr-v1-0-wp1.zarr
observations/atmos/gridded/in-situ/dwd/gpcc/...
observations/atmos/in-situ/station/dwd/...
observations/ocean/in-situ/float/argo/...
```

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

## Inside a gridded store

```
<store>.zarr/
  1hr/mean/level_08 ... level_00
  mon/mean/level_08 ... level_00
  fx/point/level_08 ... level_00      fixed fields
```

- Frequencies: `15min`, `30min`, `1hr`, `3hr`, `6hr`, `day`, `mon`, `yr`, `fx`
- Methods: `point`, `mean`, `min`, `max`, and `sum` for totals over the interval
  that are not rates, such as sunshine duration in `s`. Precipitation and other
  fluxes are rates and go into `mean`
- Coupled stores start with the realm: `ocean/day/mean/level_08`
- A published store ends at its last real time step. No empty steps at the end
  for later: filling them would change published values.

## Inside an in-situ store

> **Proposal**, not used for a real dataset yet.

There is no pyramid and no `level_NN`. The data stays at its real places. If you
want a map, average the points to a grid and publish that as `gridded/in-situ`.

**Fixed places** (`station`, `tower`, `profiler`, `mooring`):

```
<store>.zarr/
  day/mean/      tas, pr, ...   (time, station) or (time, station, height)
                 time, station, latitude, longitude, altitude
```

All stations share one time axis, with NaN where a station has no value. A new
station changes the size of published arrays, so it needs the next `wp`.

**Moving platforms** (`radiosonde`, `aircraft`, `ship`, `buoy`, `float`,
`glider`): one group `irregular/point`, following the
[CF conventions](https://cfconventions.org/) for discrete sampling geometries.
Every value has its own time and position. The check for appended data does not
support these yet.

## The pyramid

| | |
|---|---|
| Grid | HEALPix, nested, on WGS 84 |
| Finest level | about one cell per source cell: `round(log2(58.6 / resolution_deg))` |
| Remapping | conservative |
| Coarser levels | mean of the 4 children, if at least 2 are valid; down to level 0 |
| Data | `float32`, NaN for missing, `(time, cell)` or `(time, lev, cell)` |
| Chunks | 16 time steps x 65536 cells |
| Shards | up to 32 MiB along `cell`, not along `time`. Exception: stores with very many small objects may set `[run] shard_steps` (see [recipe-format](recipe-format.md#run-optional)) |
| Compression | bit rounding (at least 7 bits kept), then zstd; fixed fields are not rounded |
