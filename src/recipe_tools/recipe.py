"""Read and check ``recipe.toml`` files."""

from __future__ import annotations

import ast
import math
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

PART = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
GROUP = re.compile(
    r"((atmos|ocean|land|seaice)/)?"
    r"((15min|30min|1hr|3hr|6hr|day|mon|yr)/(point|mean|min|max|sum)|fx/point)"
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
    "level_type": (str, list),
    "bbox": list,
}
OPTIONAL_FACETS = {
    "ensemble",
    "driving_model",
    "rcm_name",
    "rcm_version",
    "domain",
    "data_type",
}
DATA_TYPES = ("observations", "reanalysis", "model")
# data_type of a store when the recipe does not set it: follows from the kind
DATA_TYPE_OF_KIND = {
    "observations": "observations",
    "reanalysis": "reanalysis",
    "regional": "model",
    "global": "model",
}
RECIPE_FUNCTIONS = ("files", "open_files")
FX = "fx/point"

# Optional [run] table: what the conversion program needs beyond the store
# description. Allowed at the top level (all stores) and in a [[store]] (that store).
CHUNK_TIME = 16  # time steps per chunk, docs/store-rules.md
KEEPBITS_FLOOR = 7  # bit rounding keeps at least this many mantissa bits
AUTH = ("earthdata", "earthdata-token")
RUN_INTS = {
    "download_threads": 1,
    "task_workers": 1,
    "task_processes": 1,
    "task_steps": CHUNK_TIME,
    "shard_steps": CHUNK_TIME,
    "shard_steps_finest": CHUNK_TIME,
    "keepbits_default": KEEPBITS_FLOOR,
    "sparse_block_level": 0,
}
RUN_STRINGS = {"provider", "derived_note", "auth", "template_start"}
RUN_TABLES = {
    "host_limits",
    "check_vars",
    "keepbits",
    "level_type",
    "attrs",
    "time",
    "levels",
}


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
    optional = path_keys | {"form", "platform", "published", "changes", "run"}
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


def run_options(data: Mapping[str, Any], store: Mapping[str, Any]) -> dict[str, Any]:
    """Return the [run] options of one store: the top-level table, then the store's.

    Tables (``time``, ``keepbits``, ...) are merged key by key.
    """
    top = data.get("run", {})
    own = store.get("run", {})
    merged: dict[str, Any] = dict(top) if isinstance(top, dict) else {}
    for key, value in (own if isinstance(own, dict) else {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    return merged


def _is_time(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _check_run(table: object, where: str, groups: set[str], report: Report) -> None:
    """Check the types and values of a [run] table (top level or one store)."""
    if not isinstance(table, dict):
        report.errors.append(f"[{where}] must be a table")
        return
    spot = f"{where}.run" if where != "run" else "run"
    for key, value in table.items():
        if key in RUN_INTS:
            if not isinstance(value, int) or isinstance(value, bool):
                report.errors.append(f"[{spot}] '{key}' must be a whole number")
            elif value < RUN_INTS[key]:
                least = RUN_INTS[key]
                report.errors.append(f"[{spot}] '{key}' must be at least {least}")
            elif "steps" in key and value % CHUNK_TIME:
                report.errors.append(
                    f"[{spot}] '{key}' must be a multiple of {CHUNK_TIME} (the chunk)"
                )
        elif key in RUN_STRINGS:
            if not isinstance(value, str) or not value.strip():
                report.errors.append(f"[{spot}] '{key}' must be a text")
            elif key == "auth" and value not in AUTH:
                known = ", ".join(AUTH)
                report.errors.append(f"[{spot}] 'auth' must be one of {known}")
            elif key == "template_start" and not _is_time(value):
                report.errors.append(f"[{spot}] 'template_start' is not a time")
        elif key in RUN_TABLES:
            if not isinstance(value, dict):
                report.errors.append(f"[{spot}] '{key}' must be a table")
            else:
                _check_run_table(key, value, spot, groups, report)
        else:
            report.errors.append(f"[{spot}] does not know '{key}' (typo?)")
    task = table.get("task_steps", CHUNK_TIME)
    for key in ("shard_steps", "shard_steps_finest"):
        shard = table.get(key)
        if isinstance(shard, int) and isinstance(task, int) and shard and task % shard:
            report.errors.append(f"[{spot}] '{key}' must divide 'task_steps'")


def _check_run_table(
    key: str, table: dict[str, Any], spot: str, groups: set[str], report: Report
) -> None:
    for name, value in table.items():
        if key in ("check_vars", "level_type", "time", "levels") and name not in groups:
            report.errors.append(f"[{spot}.{key}] '{name}' is not a group of the store")
        if key == "keepbits" and (
            not isinstance(value, int)
            or isinstance(value, bool)
            or not KEEPBITS_FLOOR <= value <= 23
        ):
            report.errors.append(
                f"[{spot}.keepbits] '{name}' must be {KEEPBITS_FLOOR} to 23 bits"
            )
        elif key == "levels" and (
            not isinstance(value, int) or isinstance(value, bool) or value < 0
        ):
            report.errors.append(f"[{spot}.levels] '{name}' must be a HEALPix level")
        elif key == "host_limits" and (not isinstance(value, int) or value < 1):
            report.errors.append(f"[{spot}.host_limits] '{name}' must be at least 1")
        elif key == "check_vars" and not (
            isinstance(value, list) and all(isinstance(v, str) for v in value)
        ):
            report.errors.append(f"[{spot}.check_vars] '{name}' must list names")
        elif key == "time":
            pair = isinstance(value, list) and len(value) == 2
            if not (pair and all(map(_is_time, value))):
                report.errors.append(
                    f"[{spot}.time] '{name}' needs two times: first and last step"
                )
            elif datetime.fromisoformat(value[0]) > datetime.fromisoformat(value[1]):
                report.errors.append(f"[{spot}.time] '{name}' ends before it starts")
        elif key == "attrs" and (
            not isinstance(value, (str, int, float, list)) or isinstance(value, bool)
        ):
            report.errors.append(f"[{spot}.attrs] '{name}' must be a text or number")


def _check_runs(data: Mapping[str, Any], stores: list[Any], report: Report) -> None:
    """Check [run] at the top level and in every store; time ranges for every group."""
    every: set[str] = set()
    for store in stores:
        if isinstance(store, dict) and isinstance(store.get("groups"), list):
            every |= {str(group) for group in store["groups"]}
    if "run" in data:
        _check_run(data["run"], "run", every, report)
    used = "run" in data
    for number, store in enumerate(stores, 1):
        if not isinstance(store, dict):
            continue
        groups = {str(group) for group in store.get("groups", [])}
        if "run" in store:
            used = True
            _check_run(store["run"], f"store {number}", groups, report)
    if not used:
        return
    for number, store in enumerate(stores, 1):
        if not isinstance(store, dict) or not is_gridded(store):
            continue
        options = run_options(data, store)
        times = options.get("time", {})
        block = options.get("sparse_block_level")
        level = store.get("finest_level")
        if isinstance(block, int) and isinstance(level, int) and block > level:
            report.errors.append(
                f"[store {number}] 'sparse_block_level' is finer than 'finest_level'"
            )
        levels = options.get("levels", {})
        for group, finer in levels.items() if isinstance(levels, dict) else []:
            if isinstance(finer, int) and isinstance(level, int) and finer > level:
                report.errors.append(
                    f"[store {number}] level of '{group}' is finer than 'finest_level'"
                )
        for group in store.get("groups", []):
            if group != FX and isinstance(times, dict) and group not in times:
                report.errors.append(
                    f"[store {number}] group '{group}' needs a time range in [run.time]"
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
    top = _keys(data, "top level", tables | {"store": list}, {"run", "display"}, report)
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
    _check_runs(data, stores, report)
    paths = list(published_paths(data, only_published=False))
    if len(paths) != len(set(paths)):
        report.errors.append("two stores have the same path")
    from .display import check_display  # it uses the helpers above

    check_display(data, folder, report)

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
