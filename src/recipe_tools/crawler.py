"""Write the metadata-crawler config of the Waterpark stores.

One merged file: dataset sections, then the shared dialect
(``catalogue/drs-dialect.toml``). The section name becomes the ``dataset``
facet of every entry crawled from it (one STAC collection per product).

Two ways to find the stores:

- from the recipes (default, offline): every ``[[store]]``.
- ``--discover``: list every bucket of the endpoint (needs keys, from the AWS
  environment or a profile) except those in ``--exclude-buckets FILE``, and
  walk each one folder by folder down to the ``*.zarr`` entries. This finds
  stores without a recipe too. The bucket list is kept by the crawl (on main
  of freva-org/waterpark), not here; without the option nothing is excluded.

A product (kind) is a store name without its version ``-wpN``; a name without
a version is a kind of its own. The section name is the kind; where two
folders hold the same kind (NUKLEUS: one per experiment) the folder parts that
tell them apart are added.

``root_path``: the crawler marks as latest the highest wpN of each kind among
the direct children of the root. A folder that holds only the versions of one
kind is therefore the root of its section, and "all" gets every version. A
folder with several kinds (or other entries) would merge them into one
dataset, and ``glob_pattern`` cannot split them (it is not applied to a store
that is a direct child of the root), so there each kind gets its own section
rooted at its highest version. Older versions of such kinds are then only
"latest" in no index and not in "all"; a new wpN needs no change by hand,
because discovery runs before every crawl.

The crawler reads anonymously through the routed public endpoint: its routing
table maps the first part of the path (the bucket name, which is the store
``kind``: observations, reanalysis, regional, global) to the real location.

Each section also gets ``defaults`` for the facets that follow from the path
(``path_facets``): ``data_type`` (shown as "collection"), ``product`` and
``realm``. The
dialect does not read them from the store attributes, so these values win.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .recipe import store_path

DIALECT = Path("catalogue") / "drs-dialect.toml"
DRS_FORMAT = "waterpark"
ENDPOINT = "https://s3.waterpark.dkrz.de"  # routed, anonymous read
VERSION = re.compile(r"-(?P<version>wp\d+)\.zarr$")  # = the dialect's version_pattern


@dataclass(frozen=True)
class Entry:
    """One store as the crawler sees it."""

    recipe: str
    path: str  # public path with -wpN.zarr

    @property
    def folder(self) -> str:
        """Return the product folder of the store."""
        return self.path.rsplit("/", 1)[0]

    @property
    def name(self) -> str:
        """Return the kind: the store name without ``-wpN`` and ``.zarr``."""
        base = self.path.rsplit("/", 1)[1]
        return VERSION.sub("", base).removesuffix(".zarr")

    @property
    def version(self) -> int:
        """Return N of ``-wpN``, 0 without a version."""
        match = VERSION.search(self.path)
        return int(match["version"][2:]) if match else 0


def entries(root: Path, recipes: Iterable[str], legacy: set[str]) -> list[Entry]:
    """Return the stores of *recipes* (all recipes in the new format if empty)."""
    names = list(recipes)
    if not names:
        names = sorted(
            p.name
            for p in (root / "recipes").iterdir()
            if (p / "recipe.toml").is_file() and p.name not in legacy
        )
    out = []
    for name in names:
        if name in legacy:
            raise ValueError(f"{name}: old format, no stores to crawl")
        path = root / "recipes" / name / "recipe.toml"
        if not path.is_file():
            raise ValueError(f"{name}: no recipe.toml")
        data = tomllib.loads(path.read_text("utf-8"))
        out += [Entry(name, store_path(store)) for store in data.get("store", [])]
    return out


def _section_names(stores: list[Entry]) -> dict[Entry, str]:
    by_name: dict[str, list[Entry]] = defaultdict(list)
    for entry in stores:
        by_name[entry.name].append(entry)
    out = {}
    for name, same in by_name.items():
        if len(same) == 1:
            out[same[0]] = name
            continue
        parts = [e.folder.split("/") for e in same]
        if len({len(p) for p in parts}) == 1:
            differ = [i for i in range(len(parts[0])) if len({p[i] for p in parts}) > 1]
        else:  # different depths: the whole folder
            differ = list(range(max(len(p) for p in parts)))
        for entry, part in zip(same, parts, strict=True):
            out[entry] = "-".join([name, *(part[i] for i in differ if i < len(part))])
    if len(set(out.values())) != len(out):
        raise ValueError("two stores get the same crawler dataset name")
    return out


def path_facets(path: str) -> dict[str, str]:
    """Return the catalogue facets that follow from the public path of a store.

    - ``data_type``: the kind, the first part of the path (observations,
      reanalysis, regional, global). The databrowser shows it as "collection".
    - ``realm``: the second part of the path (atmos, ocean, land, ...).
    - ``product``: the dataset family people search for.
      Observations and reanalysis: the ``<product>`` folder that holds the store
      (``.../noaa-cpc/cmorph/cmorph-cdr-v1-0-wp1.zarr`` -> ``cmorph``).
      Global runs: the ``<project>`` folder (``global/atmos/nextgems/...``).
      Regional runs: the first word of the store name, because ``<project>`` is
      the umbrella (``cordex``): ``nukleus-gerics-era5-wp1.zarr`` -> ``nukleus``.
    """
    parts = path.strip("/").split("/")
    kind, store = parts[0], parts[-1]
    if kind == "regional":
        product = store.split("-", 1)[0]
    elif kind == "global" and len(parts) > 3:
        product = parts[2]
    else:
        product = parts[-2] if len(parts) > 1 else kind
    realm = parts[1] if len(parts) > 2 else ""
    out = {"data_type": kind, "product": product}
    if realm:
        out["realm"] = realm
    return out


def _section(root: str, endpoint: str, store: str) -> dict[str, Any]:
    return {
        "root_path": f"s3://{root}",
        "drs_format": DRS_FORMAT,
        "fs_type": "s3",
        "storage_options": {"anon": True, "endpoint_url": endpoint},
        "defaults": path_facets(store),
    }


def sections(
    stores: list[Entry],
    endpoint: str = ENDPOINT,
    others: dict[str, bool] | None = None,
) -> dict[str, dict[str, Any]]:
    """Return the dataset sections for *stores* (see the module doc).

    *others*: folders that hold entries besides the stores (discovery); their
    kinds are rooted at the store, never at the folder.
    """
    others = others or {}
    kinds: dict[str, dict[str, list[Entry]]] = defaultdict(lambda: defaultdict(list))
    for entry in stores:
        kinds[entry.folder][entry.name].append(entry)
    newest: dict[Entry, bool] = {}  # highest version of each kind -> folder root?
    for folder, by_kind in kinds.items():
        clean = len(by_kind) == 1 and not others.get(folder, False)
        for versions in by_kind.values():
            newest[max(versions, key=lambda e: (e.version, e.path))] = clean
    out = {}
    for entry, section in _section_names(list(newest)).items():
        root = entry.folder if newest[entry] else entry.path
        out[section] = _section(root, endpoint, entry.path)
    return dict(sorted(out.items()))


def excluded_buckets(path: Path) -> set[str]:
    """Return the bucket names in *path*: one per line, ``#`` starts a comment.

    Blank lines are ignored. A missing file is an error.
    """
    if not path.is_file():
        raise ValueError(f"no bucket list at {path}")
    names = (line.split("#", 1)[0].strip() for line in path.read_text().splitlines())
    return {name for name in names if name}


def discover(fs: Any, exclude: set[str]) -> tuple[list[Entry], dict[str, bool]]:
    """Return the stores in all buckets of *fs* but *exclude*, and other folders.

    Walks with one listing per folder (the endpoint refuses recursive
    listings) and never lists inside a ``*.zarr`` entry. The second value says
    for each folder with stores whether it holds anything else.
    """
    stores: list[Entry] = []
    others: dict[str, bool] = {}
    buckets = sorted(str(b["name"]).strip("/") for b in fs.ls("", detail=True))
    stack = [b for b in buckets if b not in exclude]
    while stack:
        folder = stack.pop()
        found, extra = [], False
        for item in fs.ls(folder, detail=True, refresh=True):
            name = str(item["name"]).rstrip("/")
            if name == folder:
                continue
            if name.endswith(".zarr"):
                found.append(Entry("", name))
            else:
                extra = True
                if item.get("type") == "directory":
                    stack.append(name)
        if found:
            stores += found
            others[folder] = extra
    return sorted(stores, key=lambda e: e.path), others


def _key(name: str) -> str:
    bare = name.isascii() and name.replace("-", "").replace("_", "").isalnum()
    return name if bare else json.dumps(name)


def render(table: dict[str, dict[str, Any]], dialect: str) -> str:
    """Return the config file: the dataset sections, then the dialect."""
    lines = [
        "# metadata-crawler config of the Waterpark stores, written by",
        "# `recipes crawler-config` from the recipes. Do not edit; run it again.",
        "# Anonymous read through the routed public endpoint: the first part of",
        "# each root_path is the store kind, not a real bucket.",
    ]
    for name, section in table.items():
        key = _key(name)
        lines += ["", f"[{key}]"]
        for field, value in section.items():
            if not isinstance(value, dict):
                lines.append(f"{field} = {json.dumps(value)}")
        for field, value in section.items():
            if isinstance(value, dict):
                lines.append(f"[{key}.{field}]")
                lines += [f"{k} = {json.dumps(v)}" for k, v in value.items()]
    return "\n".join(lines) + "\n\n" + dialect


def crawler_config(
    root: Path,
    recipes: Iterable[str],
    legacy: set[str],
    endpoint: str = ENDPOINT,
) -> str:
    """Return the whole crawler config for *recipes*."""
    stores = entries(root, recipes, legacy)
    dialect = (root / DIALECT).read_text("utf-8")
    return render(sections(stores, endpoint), dialect)


def discovered_config(
    root: Path, fs: Any, exclude: set[str], endpoint: str = ENDPOINT
) -> str:
    """Return the whole crawler config for the stores found in *fs*."""
    stores, others = discover(fs, exclude)
    if not stores:
        raise ValueError("no stores found: are the keys set?")
    dialect = (root / DIALECT).read_text("utf-8")
    return render(sections(stores, endpoint, others), dialect)
