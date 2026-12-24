# CERES SYN1deg-1Hour Edition 4B

NASA CERES SYN1deg, hourly, Edition 4B: top-of-atmosphere and surface radiation
fluxes and cloud cover on a 1 deg grid, from CERES and geostationary satellites.
This store has 12 variables in `1hr/mean`.

## Getting the source files

- ASDC serves the files only from the cloud and needs an Earthdata login. The
  bearer token fails at the ASDC egress (401 invalid_token, 500, 502 at /login;
  12 of 12 tries), so `auth = "earthdata"` logs in through `~/.netrc` on the
  URS redirect. That works: 719 MiB in 43-44 s with the login, 28 s with
  cookies. URS resets TLS now and then (3 of 10 tries), so retries are needed.
- The 6-digit configuration code in the file names changes over the record. The
  names come from a CMR granule search, cached in `$RECIPE_CACHE`.
- 9,435 daily files of about 719 MiB, 6.5 TiB in all. Reading needs `pyhdf`
  (HDF4).

## Known problems

- No granules 2022-04-01..2022-12-31 (275 days, a gap in the 1Hour product);
  written as NaN. Not yet asked at ASDC.
- `rlutcs` is 4.5 % NaN in the source (no clear sky).
- Level 7 for a 1 deg source was a decision of the owner (level 6 would be about
  0.9 deg). `recipes check` warns that level 7 is finer than the source.
- The variable list (observed TOA fluxes, adjusted surface fluxes, total cloud
  cover) was not confirmed with the users. Grid and SDS from the Data Products
  Catalog for Edition 4A, checked on one 4B file (2010-01-01).

## Checked

A 2-day test store (2010-01-01..02, `1hr/mean`, still level 6): 94 MB, 3 of 3
tasks, global-mean check within 0.21 % of the spatial std, opens anonymously
over S3, facets and licence on root, groups and levels. Source daily global
means 2010-01-01: rsdt 351.8, rsut 104.9, rlut 235.4, rsds 194.0 W m-2,
clt 67.2 %.

Size estimate: one 2D variable at level 6 about 45 GB uncompressed, so about
2.2 TB for 12 variables at level 7, before compression.

Not tested: level 7 on a test store, and many download streams at once.
