# CMORPH CDR v1.0

NOAA Climate Data Record of the CPC Morphing Technique (CMORPH), bias-adjusted
(ADJ), version 1.0. Satellite precipitation between 60S and 60N, every 30 minutes
on an 8 km grid, and daily on 0.25 deg.

## Getting the source files

No login. The files come from the anonymous AWS mirror of NCEI
(`noaa-cdr-precip-cmorph-pds`), which has the same tree and file names as NCEI
`access/`. One 30 min file per hour (two steps, HH:00 and HH:30), about 1.7 MB;
the whole 30 min record is about 0.4 TB.

## Known problems

- Data only between 60S and 60N; everything outside is NaN in the store. Valid
  data reaches the edge rows.
- Source: int16, scale 0.01 mm/hr (30 min) or 0.1 mm/day (daily),
  missing value -999 (about 0.3 % of the values).
- `day/mean` is on level 8 (0.25 deg source), `30min/mean` on level 10. Level 10
  over-samples the 8 km grid a little; level 9 (about 12.7 km) would lose detail.
- Recent months have gaps (2026-04 one day missing, 2026-06 only 12 days), so the
  store stops at 2025-12-31.

## Checked

A test store of 2010-01-01..02 (96 steps, 30 min) and 32 days (daily):

- global mean within 0.32 % (30 min) and 0.82 % (daily) of the spatial std
- band mean -0.17 %; NaN poleward of 60.5 deg
- chunks and shards as in the store rules

A 4-day test after setting `task_workers = 4`: 6 s instead of 13 s per task,
checks 0.33 % and 0.83 %.

Estimate for the full 30 min record (490,560 steps): about 2.6 TB compressed and
85 node hours. The daily group is about 20 GB.

Not tested: the edge band at 60 deg, because the source is 0 in the last 0.4 deg
before 60 deg in January 2010.
