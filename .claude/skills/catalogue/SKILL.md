---
name: catalogue
description: Make Waterpark stores findable - how a store gets into the databrowser (freva) and the STAC Browser, and what to do when it does not. Use when a store was written and should show up, or for questions about facets, titles or versions in the catalogue.
---

# Catalogue

Everything about the catalogue is in freva-org/waterpark, folder
[catalogue](https://github.com/freva-org/waterpark/blob/main/catalogue/README.md): the crawler config, the facet rules
(`drs-dialect.toml`), product texts (`products.toml`), STAC and Solr.

- Nothing to register: the crawl walks all buckets twice a day and finds every
  `*.zarr`. It can also be started by hand (Actions -> Crawl).
- One entry per group and level. Check after a crawl: the number of entries is
  groups x levels per store.
- `product`, `realm` and the kind of data come from the store path, frequency,
  statistic and level from the group; the rest from the store's attributes.
- The crawl warns on its run page about stores without a time range (left out
  of STAC) and about missing facets.
- A facet that an existing store lacks goes into `products.toml`, not into the
  published store.
