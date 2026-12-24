"""Build a store tree (``wp0``) whose levels link to existing flat zarr v2 stores.

Until the real stores (zarr v3, the hub's layout) exist, a tree of plain zarr v2
groups whose level groups are symlinks to existing per-level stores, e.g. older
ERA5 HEALPix stores:

    <store>.zarr/              .zgroup, .zattrs (facets), [.zmetadata]
      1hr/point/level_07  ->   <src>/PT1H/level_7.zarr
      day/mean/level_07   ->   <src>/P1D/level_7.zarr

usage:
  python link_datatree.py <target store dir> <source dir> <attrs json>
      [--consolidate] [--groups 1hr/point=PT1H,day/mean=P1D,mon/mean=P1M]

The attrs file is JSON: ``{"root": {...}, "groups": {"1hr/point": {...}}}`` with
the facets and licence attributes of the store.

--consolidate writes .zmetadata at the root with the metadata of every level
(fast opening; rerun it when the source stores change, e.g. new time steps).
Without it, readers find the groups by listing and read each level's own
.zmetadata. Creates only the target tree; never changes the source stores.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path

ELLIPSOID = {
    "name": "WGS84",
    "semi_major_axis": 6378137.0,
    "inverse_flattening": 298.257223563,
}


def multiscales(levels: list[int]) -> dict:
    """Multiscales group attribute as grid-doctor writes it (finest level first)."""
    finest = max(levels)
    layout = []
    for level in sorted(levels, reverse=True):
        item = {"asset": f"level_{level:02d}", "dggs": {"refinement_level": level}}
        if level == finest:
            item["dggs"] = {
                "name": "healpix",
                "refinement_level": level,
                "indexing_scheme": "nested",
                "spatial_dimension": "cell",
                "ellipsoid": ELLIPSOID,
                "coordinate": "cell",
                "compression": "none",
            }
        else:
            item["derived_from"] = f"level_{finest:02d}"
            item["transform"] = {"scale": [float(2 ** (finest - level))]}
        layout.append(item)
    return {"layout": layout}


def write_json(path: Path, content: dict) -> None:
    """Write *content* to *path*, making the folders."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content, indent=1))


def main() -> None:
    """Build the link tree."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("target", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument(
        "attrs", type=Path, help="json: root attrs and per-group extras"
    )
    parser.add_argument("--groups", default="1hr/point=PT1H,day/mean=P1D,mon/mean=P1M")
    parser.add_argument("--consolidate", action="store_true")
    args = parser.parse_args()

    spec = json.loads(args.attrs.read_text())
    root_attrs, group_attrs = spec["root"], spec.get("groups", {})
    target = args.target
    if target.exists() and any(target.iterdir()):
        raise SystemExit(f"{target} exists and is not empty; remove it first")
    group = {"zarr_format": 2}
    meta: dict[str, dict] = {".zgroup": group, ".zattrs": root_attrs}
    write_json(target / ".zgroup", group)
    write_json(target / ".zattrs", root_attrs)

    for item in args.groups.split(","):
        name, src = item.split("=")
        freq = name.split("/")[0]
        extra = group_attrs.get(name, {})
        freq_attrs = {
            **root_attrs,
            **{k: v for k, v in extra.items() if k != "time_aggregation"},
        }
        levels = sorted(
            int(m.group(1))
            for p in (args.source / src).iterdir()
            if (m := re.fullmatch(r"level_(\d+)\.zarr", p.name))
        )
        method_attrs = {**root_attrs, **extra, "multiscales": multiscales(levels)}
        for path, attrs in ((freq, freq_attrs), (name, method_attrs)):
            if not (target / path / ".zgroup").exists():
                write_json(target / path / ".zgroup", group)
                write_json(target / path / ".zattrs", attrs)
            meta[f"{path}/.zgroup"] = group
            meta[f"{path}/.zattrs"] = attrs
        for level in levels:
            link = target / name / f"level_{level:02d}"
            os.symlink(args.source / src / f"level_{level}.zarr", link)
            if args.consolidate:
                level_meta = json.loads((link / ".zmetadata").read_text())["metadata"]
                for key, value in level_meta.items():
                    meta[f"{name}/level_{level:02d}/{key}"] = value
        print(f"{name}: levels {levels[0]}..{levels[-1]} -> {args.source / src}")
    if args.consolidate:
        write_json(
            target / ".zmetadata", {"zarr_consolidated_format": 1, "metadata": meta}
        )
        print(f".zmetadata: {len(meta)} keys")


if __name__ == "__main__":
    main()
