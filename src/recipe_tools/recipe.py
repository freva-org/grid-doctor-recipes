"""Read and check ``recipe.toml`` files."""

from __future__ import annotations

import ast
import math
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PART = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
GROUP = re.compile(
    r"((atmos|ocean|land|seaice)/)?"
    r"((15min|30min|1hr|3hr|6hr|day|mon|yr)/(point|mean|min|max)|fx/point)"
)
# Ships, balloons and floats do not measure at fixed intervals.
IRREGULAR = "irregular/point"
REALMS = ("atmos", "ocean", "land", "seaice", "coupled")
STATUS = ("draft", "active", "retired")

# Path below the realm, for each kind of data.
PATHS = {
    "observations": ("{form}", "{platform}", "{institute}", "{product}"),
    "reanalysis": ("{institute}", "{product}"),
    "regional": ("{project}", "{domain}", "{experiment}"),
    "global": ("{project}", "{experiment}"),
}

# Observations: what form the data has, and what measured it.
PLATFORMS = {
    "gridded": ("satellite", "radar", "in-situ", "merged"),
    "in-situ": (
        "station",
        "tower",
        "profiler",
        "radiosonde",
        "aircraft",
        "ship",
        "buoy",
        "mooring",
        "float",
        "glider",
    ),
}

RECIPE_KEYS = {"name": str, "title": str, "status": str, "maintainers": list}
SOURCE_KEYS = {
    "description": str,
    "institution": str,
    "url": str,
    "references": str,
    "citation": str,
}
LICENCE_KEYS = {"spdx": str, "name": str, "url": str, "conditions": str}
STORE_KEYS = {
    "kind": str,
    "realm": str,
    "name": str,
    "wp": int,
    "groups": list,
    "size_tb": (int, float),
    "facets": dict,
}
FACET_KEYS = {
    "institute": str,
    "model": str,
    "experiment": str,
    "data_type": str,
    "level_type": (str, list),
    "bbox": list,
}
OPTIONAL_FACETS = {"ensemble", "driving_model", "rcm_name", "rcm_version"}
DATA_TYPES = ("observations", "reanalysis", "model")
RECIPE_FUNCTIONS = ("files", "open_files")


@dataclass
class Report:
    """What a check found. Errors block a merge, warnings do not."""

    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _keys(
    table: object,
    where: str,
    required: Mapping[str, Any],
    optional: set[str],
    report: Report,
) -> dict[str, Any]:
    """Check the keys and types of a table; return the well-typed part."""
    if not isinstance(table, dict):
        report.errors.append(f"[{where}] is missing")
        return {}
    good: dict[str, Any] = {}
    for key, kind in required.items():
        value = table.get(key)
        if value is None:
            report.errors.append(f"[{where}] needs '{key}'")
        elif not isinstance(value, kind) or isinstance(value, bool):
            report.errors.append(f"[{where}] '{key}' has the wrong type")
        elif isinstance(value, str) and not value.strip():
            report.errors.append(f"[{where}] '{key}' is empty")
        else:
            good[key] = value
    for key in table.keys() - required.keys() - optional:
        report.errors.append(f"[{where}] does not know '{key}' (typo?)")
    return good


def finest_level(resolution_deg: float) -> int:
    """Return the HEALPix level with about one cell per source cell."""
    return round(math.log2(58.6 / resolution_deg))


def store_path(store: Mapping[str, Any]) -> str:
    """Return the public path of a store.

    Raises ``ValueError`` if a part is missing or not allowed.
    """
    kind = store.get("kind")
    if kind not in PATHS:
        raise ValueError(f"'kind' must be one of {', '.join(PATHS)}")
    if store.get("realm") not in REALMS:
        raise ValueError(f"'realm' must be one of {', '.join(REALMS)}")
    if kind == "observations":
        form = store.get("form")
        if form not in PLATFORMS:
            raise ValueError(f"'form' must be one of {', '.join(PLATFORMS)}")
        if store.get("platform") not in PLATFORMS[form]:
            raise ValueError(
                f"'platform' for {form} data must be one of "
                f"{', '.join(PLATFORMS[form])}"
            )
    parts = [kind, str(store["realm"])]
    for part in PATHS[kind]:
        if part.startswith("{"):
            key = part.strip("{}")
            if key not in store:
                raise ValueError(f"{kind} stores need '{key}'")
            parts.append(str(store[key]))
        else:
            parts.append(part)
    parts.append(str(store.get("name", "")))
    for part in parts:
        if not PART.fullmatch(part):
            raise ValueError(
                f"'{part}' may only use lowercase letters, digits and hyphens"
            )
    if re.search(r"-wp\d+$", parts[-1]):
        raise ValueError("leave '-wpN' out of 'name', it comes from 'wp'")
    return "/".join(parts) + f"-wp{store.get('wp')}.zarr"


def is_gridded(store: Mapping[str, Any]) -> bool:
    """Whether a store is a HEALPix pyramid; if not, it holds single points."""
    return store.get("form") != "in-situ"


def _check_store(store: object, where: str, level: int | None, report: Report) -> None:
    path_keys = {"institute", "product", "project", "domain", "experiment"}
    optional = path_keys | {"form", "platform", "published", "changes"}
    required: dict[str, Any] = dict(STORE_KEYS)
    if not isinstance(store, dict) or is_gridded(store):
        required["finest_level"] = int
    good = _keys(store, where, required, optional, report)
    if not isinstance(store, dict) or not good.keys() >= {"kind", "name", "wp"}:
        return
    try:
        store_path(store)
    except ValueError as error:
        report.errors.append(f"[{where}] {error}")
    if not isinstance(store.get("published", False), bool):
        report.errors.append(f"[{where}] 'published' must be true or false")

    if good["wp"] < 1:
        report.errors.append(f"[{where}] 'wp' starts at 1")
    changes = store.get("changes", {})
    if not isinstance(changes, dict):
        report.errors.append(f"[{where}] 'changes' must be a table")
        changes = {}
    for number in range(2, good["wp"] + 1):
        if not changes.get(f"wp{number}"):
            report.errors.append(
                f"[{where}] say in 'changes' why wp{number} was needed"
            )

    groups = good.get("groups", [])
    if not groups:
        report.errors.append(f"[{where}] needs at least one group")
    for group in groups:
        if group == IRREGULAR and not is_gridded(store):
            continue
        if not isinstance(group, str) or not GROUP.fullmatch(group):
            report.errors.append(
                f"[{where}] group '{group}' is not <frequency>/<method>"
            )
        elif (group.count("/") == 2) != (good.get("realm") == "coupled"):
            report.errors.append(
                f"[{where}] group '{group}': coupled stores, and only those, "
                "start their groups with the realm"
            )
    if level is not None and good.get("finest_level", level) != level:
        report.warnings.append(
            f"[{where}] finest_level is {good['finest_level']}, the source "
            f"resolution suggests {level}. Say why in the README"
        )

    if "facets" in good:
        spot = f"{where}.facets"
        facets = _keys(good["facets"], spot, FACET_KEYS, OPTIONAL_FACETS, report)
        if facets.get("data_type", "model") not in DATA_TYPES:
            report.errors.append(
                f"[{spot}] 'data_type' must be one of {', '.join(DATA_TYPES)}"
            )
        bbox = facets.get("bbox")
        if bbox is not None and (
            len(bbox) != 4 or not all(isinstance(edge, float) for edge in bbox)
        ):
            report.errors.append(
                f"[{spot}] 'bbox' needs 4 floats: lon min, lon max, lat min, lat max"
            )


def check_recipe(folder: Path) -> Report:
    """Check one recipe folder. This never runs the recipe's code."""
    report = Report()
    for name in ("recipe.toml", "recipe.py", "README.md", "LICENSE-DATA.md"):
        if not (folder / name).is_file():
            report.errors.append(f"{name} is missing")
            continue
        lines = (folder / name).read_text("utf-8").splitlines()
        todo = [str(n) for n, line in enumerate(lines, 1) if "TODO" in line]
        if todo:
            report.errors.append(f"{name}: TODO left in line {', '.join(todo)}")
    try:
        data = tomllib.loads((folder / "recipe.toml").read_text("utf-8"))
    except (OSError, ValueError) as error:
        report.errors.append(f"cannot read recipe.toml: {error}")
        return report

    tables = {"schema": int, "recipe": dict, "source": dict, "licence": dict}
    top = _keys(data, "top level", tables | {"store": list}, set(), report)
    if top.get("schema", 1) != 1:
        report.errors.append("only schema = 1 is known")

    recipe = _keys(data.get("recipe"), "recipe", RECIPE_KEYS, set(), report)
    if recipe.get("name", folder.name) != folder.name:
        report.errors.append("[recipe] 'name' must be the folder name")
    if not PART.fullmatch(folder.name):
        report.errors.append("folder names use lowercase letters, digits, hyphens")
    if recipe.get("status", "draft") not in STATUS:
        report.errors.append(f"[recipe] 'status' must be one of {', '.join(STATUS)}")
    if recipe.get("maintainers") == []:
        report.errors.append("[recipe] needs at least one maintainer")

    stores = top.get("store", [])
    source_keys: dict[str, Any] = dict(SOURCE_KEYS)
    if any(isinstance(store, dict) and is_gridded(store) for store in stores):
        source_keys["resolution_deg"] = (int, float)
    source = _keys(data.get("source"), "source", source_keys, {"doi"}, report)
    _keys(data.get("licence"), "licence", LICENCE_KEYS, set(), report)
    level = None
    if "resolution_deg" in source:
        if source["resolution_deg"] > 0:
            level = finest_level(source["resolution_deg"])
        else:
            report.errors.append("[source] 'resolution_deg' must be positive")

    if not stores and "store" in top:
        report.errors.append("needs at least one [[store]]")
    for number, store in enumerate(stores, 1):
        _check_store(store, f"store {number}", level, report)
    paths = list(published_paths(data, only_published=False))
    if len(paths) != len(set(paths)):
        report.errors.append("two stores have the same path")

    _check_code(folder / "recipe.py", report)
    return report


def _check_code(path: Path, report: Report) -> None:
    if not path.is_file():
        return
    try:
        tree = ast.parse(path.read_text("utf-8"))
    except SyntaxError as error:
        report.errors.append(f"recipe.py has a syntax error: {error}")
        return
    names = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    for name in RECIPE_FUNCTIONS:
        if name not in names:
            report.errors.append(f"recipe.py needs a function '{name}'")


def published_paths(
    data: Mapping[str, Any], *, only_published: bool = True
) -> list[str]:
    """Return the public paths of the stores in a recipe that have a valid one."""
    paths = []
    stores = data.get("store", [])
    for store in stores if isinstance(stores, list) else []:
        if not isinstance(store, dict):
            continue
        if only_published and store.get("published") is not True:
            continue
        try:
            paths.append(store_path(store))
        except (ValueError, KeyError):
            continue
    return paths


def check_change(
    old: Mapping[str, Any], new: Mapping[str, Any], code_changed: bool
) -> Report:
    """Compare a recipe with its version on the base branch.

    A store that is published may not change its description of the data. The
    fix is a new store with a higher ``wp``, next to the old one.
    """
    report = Report()

    def by_path(data: Mapping[str, Any]) -> dict[str, Any]:
        found = {}
        for store in data.get("store", []):
            for path in published_paths({"store": [store]}, only_published=False):
                found[path] = store
        return found

    after = by_path(new)
    published = set(published_paths(old))
    for path, store in by_path(old).items():
        if path not in published:
            continue
        if path not in after:
            report.errors.append(f"{path} is published and must stay in recipe.toml")
            continue
        if after[path].get("published") is not True:
            report.errors.append(f"{path} is published, this cannot be undone")
        for key in ("groups", "finest_level", "facets"):
            if store.get(key) != after[path].get(key):
                report.errors.append(
                    f"{path} is published: '{key}' cannot change. "
                    "Add a new [[store]] with a higher wp"
                )
    if published and old.get("source") != new.get("source"):
        report.warnings.append("[source] changed: is this still the same data?")
    if published and code_changed:
        report.warnings.append(
            "recipe.py changed and has published stores. If the change alters "
            "values that are already written, it needs a new wp"
        )
    return report
