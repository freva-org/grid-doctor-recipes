# GPM IMERG Final V07B

NASA GPM IMERG Final Run, version 07B. Merged satellite and gauge precipitation,
global on 0.1 deg, every 30 minutes and monthly. The Final Run V07B ends
2025-09-30; V08 is announced.

## Getting the source files

GES DISC needs an Earthdata login (`auth = "earthdata"`) and limits bulk
downloads: it answered 503 and then refused connections after about 15 files,
also with one connection. Compute nodes behind the shared NAT were refused after
a few files; the login node and the interactive partition worked. GES DISC
tolerates one connection per address (`host_limits`).

So the half-hourly files come from mirrors where they exist:

| Time | Source |
|---|---|
| 1998-01 .. 2000-05 | GES DISC |
| 2000-06-01 .. 2025-06-30 | CEDA mirror (byte-identical, md5 checked, anonymous) |
| 2025-07 .. 2025-09 | NCAR GDEX d731000 (anonymous) |
| monthly | GES DISC |

The store attribute `download_note` says so. Earthdata credentials go only to
`urs.earthdata.nasa.gov`, not to the mirrors. The 30 min record is 486,480 files
of about 7.5 MiB (about 3.5 TiB).

## Known problems

- The files have lon before lat (transposed on read), lon -180..180.
- Time: int32 `seconds since 1980-01-06` with calendar "julian". This means
  continuous seconds since the GPS epoch, not the Julian calendar.
- lat and lon are float32 in the files; they are rounded to 3 decimals in
  float64 so that the cell bounds for the weights are exact.
- Gaps at high latitudes where there is no data are NaN.
- The variable list (4 variables) was not agreed with the users yet.
- `template_start` is 2010-01-01 so the plan does not start on GES DISC.

## Checked

- Global-mean check of a test after the reading changes: 0.04 % of the spatial
  std.
- Size: one float32 variable on level 9 with pyramid about 8.2 TB uncompressed,
  all four about 33 TB before compression (`size_tb` is this upper bound; the
  compressed size was not measured).

Not tested here: a full comparison with the GES DISC daily product.
