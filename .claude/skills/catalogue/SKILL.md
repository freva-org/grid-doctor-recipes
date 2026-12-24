---
name: catalogue
description: Make Waterpark stores findable - write the metadata-crawler config with `recipes crawler-config`, crawl the stores into the databrowser (freva), and the STAC plan. Use when a store was written or a new recipe was added and should show up in the catalogue, or for questions about dataset names, facets or versions in the catalogue.
---

# Catalogue

## Crawler config

One file for all stores, generated from the recipes:

```bash
uv run recipes crawler-config -o crawler.toml
uv run recipes crawler-config -o crawler.toml cmorph-cdr nukleus   # only these recipes
```

- Without `-o` the file goes to stdout.
- The crawler reads anonymously (`anon = true`) through the routed public
  endpoint `https://s3.waterpark.dkrz.de` (`--endpoint` or
  `$WATERPARK_S3_ENDPOINT` to change it). The routing table maps the first part
  of the public path, the store `kind` (observations, reanalysis, regional,
  global), to the real location. So `root_path` is `s3://<public path>`, e.g.
  `s3://observations/atmos/gridded/satellite/noaa-cpc/cmorph`, and the file
  holds no bucket and no keys.
- The endpoint only allows listings one level at a time (no recursive
  listings); the crawler walks folder by folder, which works.
- One section per store; the section name becomes the `dataset` facet. It is
  the store name without `-wpN`; stores with the same name (NUKLEUS, one per
  experiment) get the differing path part added
  (`nukleus-clmcom-btu-ec-earth3-veg-historical`).
- `root_path` is the product folder, so the crawler's `version_pattern` puts
  only the highest `wpN` into "latest". Where one folder holds stores of
  several names (NUKLEUS), `root_path` is the store itself: run the command
  again after a new `wp`.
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
