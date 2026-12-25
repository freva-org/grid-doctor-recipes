# Waterpark recipes

Recipes that prepare climate datasets for the
[Waterpark](https://waterpark.dkrz.de) data hub: gridded data as HEALPix
pyramids, station and other in-situ data as time series. Each folder in `recipes/`
describes one dataset: where it comes from, under which licence, how to open it,
and where the result goes.

Anyone can add a dataset. You write the recipe and open a pull request. The
Waterpark team reviews it, runs it, and publishes the data. **You do not need
access to our storage.**

## Add a dataset

1. [Open an issue](../../issues/new/choose) before you write code. We tell you
   whether we can host the data.
2. Copy the template: `just new my-dataset`
3. Fill in `recipe.toml` and write the two functions in `recipe.py`.
4. Run `just check` and open a pull request.

[CONTRIBUTING.md](CONTRIBUTING.md) goes through this step by step.

## What a recipe looks like

```
recipes/my-dataset/
  recipe.toml       source, licence, name and path of the result
  recipe.py         files(): which source files; open_files(): how to open them
  README.md         known problems, what you checked
  LICENSE-DATA.md   where the provider allows us to share the data
```

A recipe holds only what is special about its dataset. Remapping, the pyramid,
chunking and metadata are the same for every gridded dataset and are done with
[grid-doctor](https://github.com/freva-org/grid-doctor).

## Recipes

| Recipe | Dataset | Stores | Status |
|---|---|---|---|
| [cmorph-cdr](recipes/cmorph-cdr) | NOAA CDR CMORPH v1.0 precipitation, 30 min and daily, 60S-60N | 1 | draft |
| [gpm-imerg](recipes/gpm-imerg) | NASA GPM IMERG Final V07B precipitation, 30 min and monthly | 1 | draft |
| [ceres-syn1deg](recipes/ceres-syn1deg) | NASA CERES SYN1deg Ed4B radiation and clouds, hourly | 1 | draft |
| [icon-dream-global](recipes/icon-dream-global) | DWD ICON-DREAM-Global v1 reanalysis, hourly and daily | 1 | draft |
| [nukleus](recipes/nukleus) | NUKLEUS CEU-3 regional climate runs over Germany, 3 km | 34 | draft |

## The one rule

**Published data never changes.** You can add new time steps to a dataset. For
everything else, a corrected value or another chunk size, we publish a new
version next to the old one (`-wp1`, `-wp2`, ...). See
[docs/store-rules.md](docs/store-rules.md).

## Catalogue

The stores are indexed with
[metadata-crawler](https://github.com/freva-org/metadata-crawler). One command
writes its config, one file for all stores. The crawl (freva-org/waterpark)
finds every store in every bucket:

```bash
uv run --extra stores recipes crawler-config --discover \
    --exclude-buckets excluded-buckets.txt -o crawler.toml
```

Listing the buckets needs keys (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`,
or `--profile`); the crawler itself then reads anonymously through the public
endpoint `https://s3.waterpark.dkrz.de` (`--endpoint` or
`$WATERPARK_CRAWL_ENDPOINT` to change it). Its routing table maps the first part
of the path (the bucket, which is the store `kind`) to the real location. The
list of buckets to leave out is kept by the crawl, one name per line; without
`--exclude-buckets` nothing is left out.

Without `--discover` the sections come from the recipes, offline and without
keys (the CI checks that every store gets one):

```bash
uv run recipes crawler-config -o crawler.toml
```

The shared dialect is in
[catalogue/drs-dialect.toml](catalogue/drs-dialect.toml). Every entry gets
`project = "waterpark"` (the Waterpark databrowser is scoped to it). Three facets
come from the path, not from the store attributes: `data_type` is the bucket
(global, observations, reanalysis, regional), `product` the dataset family
(cmorph, gpm-imerg, era5, nukleus, ...) and `grid_id` the HEALPix level of the
group (`level_10`).

## Documentation

| | |
|---|---|
| [CONTRIBUTING.md](CONTRIBUTING.md) | from idea to published dataset |
| [docs/recipe-format.md](docs/recipe-format.md) | every field of `recipe.toml`, the two functions |
| [docs/store-rules.md](docs/store-rules.md) | names, versions and layout of the stores |
| [docs/staging.md](docs/staging.md) | how data gets from a recipe to the hub |
| [AGENTS.md](AGENTS.md) | instructions for coding agents |

## Older recipes

These were written before the recipe format and are kept as they are. They are
not good examples to copy: `eerie`, `era5`, `nextgems`, `orcestra`. To bring one up to date, add its `recipe.toml` and take its name off
the `legacy` list in `pyproject.toml`.

## Licence

The code is under the [BSD 3-Clause licence](LICENSE). Each dataset has its own licence,
see `LICENSE-DATA.md` in its folder.
