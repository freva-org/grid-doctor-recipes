---
name: catalogue
description: Make Waterpark stores findable - write the metadata-crawler config with `recipes crawler-config`, crawl the stores into the databrowser (freva), and the STAC plan. Use when a store was written or a new recipe was added and should show up in the catalogue, or for questions about dataset names, facets or versions in the catalogue.
---

# Catalogue

## Crawler config

One file for all stores. Two ways to find them:

```bash
# the crawl (freva-org/waterpark): every store in every bucket
uv run --extra stores recipes crawler-config --discover \
    --exclude-buckets excluded-buckets.txt -o crawler.toml
# offline, from the recipes (CI; no keys)
uv run recipes crawler-config -o crawler.toml
uv run recipes crawler-config -o crawler.toml cmorph-cdr nukleus   # only these
```

- `--discover` lists the buckets of the endpoint. That needs keys
  (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, or `--profile`); anonymous
  listing returns no buckets. Each bucket is walked one level per listing (the
  endpoint refuses recursive listings), never inside a `*.zarr` entry.
- `--exclude-buckets FILE`: one bucket per line, `#` comments, blank lines
  ignored; a missing file is an error. The list lives on main of
  freva-org/waterpark, which passes its own file. Without the option nothing
  is left out.
- The crawler reads anonymously (`anon = true`) through the routed endpoint
  `https://s3.waterpark.dkrz.de` (`--endpoint` or `$WATERPARK_CRAWL_ENDPOINT`).
  The routing table maps the bucket, which is the store `kind` (observations,
  reanalysis, regional, global), to the real location, so `root_path` is
  `s3://<public path>`. The file holds no keys. Without `-o` it goes to stdout.
- A kind is a store name without `-wpN` (a name without a version is a kind of
  its own). The section name is the kind and becomes the `dataset` facet; the
  same kind in two folders (NUKLEUS, one per experiment) gets the differing
  folder part added (`nukleus-clmcom-btu-ec-earth3-veg-historical`).
- `root_path`: the crawler marks the highest `wpN` of each kind among the direct
  children of the root as latest. A folder with only the versions of one kind
  is the root of its section, so "all" has every version. A folder with several
  kinds or other entries would merge them into one dataset, and `glob_pattern`
  does not help (it is not applied to a store that is a direct child of the
  root). There each kind gets a section rooted at its highest version; older
  versions of such a kind are not crawled. A new `wpN` needs no change by hand
  with `--discover`; the recipe mode must be run again.
- The dialect (facets, version pattern, time range) is in
  `catalogue/drs-dialect.toml` and is appended to the file.
- The dialect needs the tree descent of metadata-crawler
  (freva-org/metadata-crawler#86): it walks to every group with arrays, one
  entry per level.

Crawl:

```bash
mdc add <dir>/catalogue.yaml --backend jsonlines -c crawler.toml
mdc add <dir>/catalogue.yaml --backend jsonlines -c crawler.toml -ds cmorph-cdr-v1-0
```

## Databrowser

One entry per group and level, with the facets of the store (project, product,
institute, model, experiment, realm, time_frequency, time_aggregation,
level_type, grid_id, ...) taken from the attributes of that level. Check after a
crawl: the number of entries is groups x levels per store, and no facet is
empty.

## STAC (plan, not built yet)

- One STAC item per `.zarr` tree (store), with its groups and levels as assets
  or a datatree description; one collection per crawler dataset.
- Versions (`-wpN`): open. Either one item per version or the latest only with
  links to older ones.
