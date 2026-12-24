# NUKLEUS CEU-3

Regional climate simulations of the NUKLEUS project over Germany (CEU-3 domain,
rotated pole, 385 x 345 cells of 0.0275 deg, about 3 km), CORDEX style. 34
simulations of four institutes (CLMcom-BTU, CLMcom-Hereon, CLMcom-KIT, GERICS),
driven by ERA5 (evaluation 2005-2014), MPI-ESM1-2-HR, EC-Earth3-Veg and MIROC6
(historical and ssp370 at 2 K and 3 K global warming levels).

Status: draft. The production run is still going.

## Stores

One store per simulation:
`regional/atmos/cordex/ceu-3/<experiment>/nukleus-<institute>-<driving>-wp1.zarr`,
with the driving model without its institution (era5, ec-earth3-veg, miroc6,
mpi-esm1-2-hr). Each store has 8 to 13 groups of 1hr/{point,mean,max},
3hr/point, 6hr/{point,mean,max}, day/{mean,max,min,sum}, mon/{mean,max}, plus
`fx/point` (orog, sftlf). The method is the last `time:` entry of the
cell_methods of a variable. Size-1 height dimensions are squeezed into the
attribute `height`; soil levels stay a dimension.

The stores are sparse: level 11 (3.2 km) down to level 4, only the cells of the
16 level-4 blocks that touch the domain (262,144 cells at level 11, of them
123,163 inside the domain).

The `[[store]]` blocks were generated from the index of the archive (groups,
time ranges, global attributes of the files). `size_tb` is the expected total of
100-120 TB split evenly over the 34 stores, not a measurement per store.

## Getting the source files

The archive is on Levante (`/work/bb1203/data_NUKLEUS_CMOR/CEU-3`, set
`NUKLEUS_ROOT` for another copy), 235 TB, one file per variable and year. The
files are read in place. The first call builds an index per simulation in
`$RECIPE_CACHE/index` (16 processes; all headers of the run). The weights need
level-11 full-sphere weights once (about 11 min and 37.6 GB for the mesh, then
about 2 min ESMF).

## Known problems

From the issue report for the data providers (draft, 23 Dec 2026), based on the
listing of all 207,372 files and the headers of all 207,241 newest-version
files:

- GERICS MIROC6 ssp370-GWL2K, day: 45 pressure-level variables (hus, ta, ua,
  va, zg at 200-1000 hPa) hold hourly data with a daily time axis (to
  2157-2182). They are left out of that store (`excluded()`, logged).
- GERICS MIROC6 ssp370-GWL2K, mon: 2047 is missing; NaN.
- CLMcom-KIT: two files cannot be read (HDF error): EC-Earth3-Veg ssp370-GWL3K
  1hr rlut 2058, MIROC6 ssp370-GWL2K 1hr ua500m 2062; those steps are NaN.
- CLMcom-KIT missing years: EC-Earth3-Veg historical pvap 1981-1983 (day, mon)
  is taken from the older version v20221103, where the files exist; MIROC6
  historical snm 1982-1983 and wsgsmax 1983 (mon 1982-1983) stay NaN.
- CLMcom-KIT 6hr: files overlap the next year in 1981-1983 (the first stamp is
  kept); file names say 00..18 UTC but the stamps are 03..21 UTC (the file
  selection is padded by 2 days).
- CLMcom-KIT EC-Earth3-Veg ssp370-GWL2K day evspsblpot: empty version
  directory, so the variable is missing.
- CLMcom-BTU: hidden partial files next to finished ones (ignored); superseded
  versions kept (newest used).
- CLMcom files have no `license` attribute. The ERA5 runs of BTU and Hereon have
  no `source_id`. For `nukleus-clmcom-hereon-era5` the model name
  `CLMcom-Hereon-CCLM-6-0-clm1` comes from the DRS directory of the run.
- 1hr instantaneous fields are stamped 00..23 UTC by CLMcom and 01..00 UTC by
  GERICS; both are kept.
- Citations come from the `comment` attribute of the files. They are empty for
  9 of the 10 GERICS runs (the ERA5 run has "original REMO runid: 065003"); the
  BTU runs all say "NUKLEUS Evaluation ...", also the scenario runs; the KIT
  text keeps its quotes. All as in the files.
- The global-mean check does not hold for regional data (the area changes
  between levels); the check is that every parent cell is the mean of its valid
  children.

## Checked

- 2 days of `1hr/point` (BTU ERA5), local and on S3: 50 variables, levels 4-11,
  chunks (16, 65536), shards (16, 262144); every parent cell is the mean of its
  valid children (relative difference at most 5.8e-3, the 7-bit rounding); cell
  ids and NaN pattern exact; orog and sftlf lossless. A write with 3 processes
  is identical to one with 1 process.
- The sparse remap equals the dense grid-doctor remap within 4e-8.
- Size: the 2-day test is 415 MB against 1.1 GB of source (7 bits).

Not tested: a full store end to end, and the index build from this recipe (the
indexes of the production run were built with the same code).
