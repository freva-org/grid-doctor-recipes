"""Write the metadata-crawler config of the Waterpark stores from the recipes.

One merged file: a dataset section per store, then the shared dialect
(``catalogue/drs-dialect.toml``). The section name becomes the ``dataset``
facet of every entry of that store (one STAC collection per store). It is the
store name without ``-wpN``; where two stores share a name (NUKLEUS: one per
experiment) the path parts that tell them apart are added.

``root_path`` is the product folder that holds the versions
``<name>-wpN.zarr``, so the crawler puts only the highest wpN into "latest".
A folder that holds stores of more than one name (NUKLEUS) would be crawled by
each of its sections, so there ``root_path`` is the store itself (the current
wpN): run the command again after a new wp.

The crawler reads the S3 credentials from the environment
(``WATERPARK_S3_KEY``, ``WATERPARK_S3_SECRET``) through its jinja ``env()``.
"""

from __future__ import annotations

import json
import tomllib
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .recipe import store_path

DIALECT = Path("catalogue") / "drs-dialect.toml"
DRS_FORMAT = "waterpark"
ENDPOINT = "https://s3.dkrz.cloud"
KEY = "{{ env('WATERPARK_S3_KEY') }}"
SECRET = "{{ env('WATERPARK_S3_SECRET') }}"  # noqa: S105  (a template, no secret)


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
        """Return the store name without ``-wpN.zarr``."""
        return self.path.rsplit("/", 1)[1].rsplit("-wp", 1)[0]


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
        differ = [i for i in range(len(parts[0])) if len({p[i] for p in parts}) > 1]
        for entry, part in zip(same, parts, strict=True):
            out[entry] = "-".join([name, *(part[i] for i in differ)])
    if len(set(out.values())) != len(out):
        raise ValueError("two stores get the same crawler dataset name")
    return out


def sections(
    stores: list[Entry], bucket: str, endpoint: str = ENDPOINT
) -> dict[str, dict[str, Any]]:
    """Return the dataset sections of the crawler config."""
    names_in: dict[str, set[str]] = defaultdict(set)
    for entry in stores:
        names_in[entry.folder].add(entry.name)
    out = {}
    for entry, section in _section_names(stores).items():
        shared = len(names_in[entry.folder]) > 1
        path = entry.path if shared else entry.folder
        out[section] = {
            "root_path": f"s3://{bucket}/{path}",
            "drs_format": DRS_FORMAT,
            "fs_type": "s3",
            "storage_options": {"endpoint_url": endpoint, "key": KEY, "secret": SECRET},
        }
    return dict(sorted(out.items()))


def _key(name: str) -> str:
    bare = name.isascii() and name.replace("-", "").replace("_", "").isalnum()
    return name if bare else json.dumps(name)


def render(table: dict[str, dict[str, Any]], dialect: str) -> str:
    """Return the config file: the dataset sections, then the dialect."""
    lines = [
        "# metadata-crawler config of the Waterpark stores, written by",
        "# `recipes crawler-config` from the recipes. Do not edit; run it again.",
        "# The crawler reads WATERPARK_S3_KEY and WATERPARK_S3_SECRET from the",
        "# environment.",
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
    bucket: str,
    endpoint: str = ENDPOINT,
) -> str:
    """Return the whole crawler config for *recipes*."""
    if not bucket:
        raise ValueError("no bucket: pass --bucket or set WATERPARK_BUCKET")
    stores = entries(root, recipes, legacy)
    dialect = (root / DIALECT).read_text("utf-8")
    return render(sections(stores, bucket, endpoint), dialect)
