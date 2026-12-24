# ICON-DREAM-Global v1

The global reanalysis of DWD with ICON on grid R03B07 (2,949,120 cells, about
13 km), 2010-01 to 2026-11, written at HEALPix level 9.

| Group | Variables |
|---|---|
| `1hr/point` | tas, tdps, ps, psl, clt, hussfc, uas, vas, sfcWind; ta, hus, ua, va, pfull, rho, wsp on model levels 111..120; tke on half levels 111..121 |
| `1hr/mean` | pr, rsdsdir, rsdsdif, rsds (= rsdsdir + rsdsdif), evspsbl |
| `day/max` | tasmax, wsgsmax |
| `day/min` | tasmin |
| `fx/point` | orog, sftlf, zg (model levels), zghalf (half levels) |

## Getting the source files

Anonymous download from DWD opendata, one GRIB2 file per variable and month.
Hourly files are 1.1-3.3 GB per variable and month for 2D fields and 20-29 GB for
3D fields; 49.4 TB in all (about 41 TB of it 3D), about 230 GB per month.
DWD answers 503 from about 6 parallel connections, so `download_threads = 2`.
Reading needs `cfgrib` and `eccodes`. The grid file (1.86 GB) is downloaded by
`grid()` and `cell_area()`.

## Known problems

- The hourly file of a month holds valid times from 21-24 UTC of the last day of
  the previous month to 00:00 of the next month; each file is clipped to its
  month.
- `QV_S` is the specific humidity at the ground, not at 2 m: `hussfc`, not
  `huss`.
- `EVAPT` has the GRIB units `kg**-2 s**-1`, a typo for kg m-2 s-1, and is
  negative upward: `evspsbl = -EVAPT`.
- `ASWDIR_S`, `ASWDIFD_S`, `EVAPT` are means since the cycle start; the hourly
  means are de-averaged (exact: the 24 h mean equals the mean of the eight
  0-3 h means).
- The daily extremes come from the hourly files (max/min of the eight 0-3 h
  cycle fields 00..21 UTC), not from the DWD daily files. The DWD daily window
  runs from 21 UTC of the previous day to 23 UTC; 28 % of the cells differ, by up
  to 11 K.
- `TMAX_2M` has spikes: about 100 cells per day more than 5 K above the hourly
  `T_2M` (max 10.7 K). Not yet asked at DWD.
- `VMAX_10M` is the 10 m gust, so `wsgsmax`, not `sfcWindmax`.
- `cell_area` in the grid file says steradian but holds m2 (sum 5.10e14).
- `level_type` is `["2d", "ml"]` for the store and `1hr/point`, `2d` for the
  other groups.

## Checked

Test 2010-01-01..02, all groups (store 60 GB: `1hr/point` 57 GB, `1hr/mean`
2.3 GB, `day/max` 67 MB, `day/min` 39 MB). Global mean within this share of the
spatial std:

| Group | Result |
|---|---|
| `1hr/point` | ta 0.35 %, hus 0.33 %, tke 0.05 %, tas 0.34 %, psl 0.05 %, clt 0.04 % |
| `1hr/mean` | pr 0.04 %, rsds 0.04 %, evspsbl 0.18 % |
| `day/max`, `day/min` | tasmax 0.35 %, wsgsmax 0.09 %, tasmin 0.34 % |

No NaN anywhere. The sum of 24 hourly `TOT_PREC` matches the DWD daily sum (rms
1.6e-4 of the std); global mean 3.22 mm/day. tasmax is on average 0.13 K above
the max of hourly tas, never below; tasmin 0.10 K below the min. zg level means
1089 m (lev 111) to 241 m (lev 120), the same on levels 9, 5 and 0. orog mean
231.2 m, sftlf 28.73 %.

Size estimate for the full record (148,272 hours, from the test, before bit
rounding): `1hr/point` 176 TB, `1hr/mean` 7 TB, daily 0.3 TB.

Not tested: tasks across a month boundary, the full run of `1hr/point`.
