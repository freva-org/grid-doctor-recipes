"""One store of a recipe: groups, attributes and the recipe's functions.

A recipe folder holds ``recipe.toml`` and ``recipe.py``. Everything the runner
needs about a store comes from there: the path, the groups and their time
ranges, facets, licence and the ``[run]`` options. Everything else (weights,
pyramid, chunks, attributes on every level) is the same for all recipes.

``recipe.py`` must define ``files(group, start, end)`` and
``open_files(paths, group)``. Both may take a keyword ``store`` (the store's
table from ``recipe.toml``, with the merged ``run`` options), ``open_files`` also
``times`` (the time steps needed). Optional functions:

- ``grid(group, sample, fetch)``: the source grid for the weights (default: the
  ``lat`` and ``lon`` coordinates of *sample*)
- ``cell_area(group, sample, fetch)``: relative cell areas for the global-mean
  check (default: cosine of the latitude)

``fetch(url)`` downloads a file into the cache and returns its local path.
"""

from __future__ import annotations

import fnmatch
import importlib.util
import inspect
import os
import sys
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any, NamedTuple, cast
from urllib.parse import urlparse

from recipe_tools.recipe import DATA_TYPE_OF_KIND, FX, run_options, store_path

if TYPE_CHECKING:
    import numpy as np
    import xarray as xr

# frequency -> (pandas offset alias, ISO 8601 duration, unit of the time axis)
FREQUENCIES: dict[str, tuple[str, str | None, str]] = {
    "15min": ("15min", "PT15M", "minutes"),
    "30min": ("30min", "PT30M", "minutes"),
    "1hr": ("1h", "PT1H", "hours"),
    "3hr": ("3h", "PT3H", "hours"),
    "6hr": ("6h", "PT6H", "hours"),
    "day": ("1D", "P1D", "days"),
    "mon": ("MS", "P1M", "days"),
    "yr": ("YS", "P1Y", "days"),
    "fx": ("fx", None, ""),
}
# method -> (freva time_aggregation, CF cell_methods word)
METHODS = {
    "mean": ("mean", "mean"),
    "point": ("inst", "point"),
    "max": ("max", "maximum"),
    "min": ("min", "minimum"),
    "sum": ("acc", "sum"),
}

DERIVED = (
    "Derived data, not the original {provider} product: remapped conservatively to "
    "nested HEALPix on WGS 84 and coarsened to lower levels at DKRZ with grid-doctor; "
    "variables renamed and converted to SI/CMIP units (source name in original_name). "
    "No endorsement by {provider} is implied."
)
VERSION_POLICY = (
    "Tooling version wpN (store name suffix -wpN): any change by the conversion to "
    "data already written (values, compression, layout, metadata) gives wpN+1 under a "
    "new store name; appending time steps keeps it; a published store is never "
    "changed in place."
)
KEEPBITS_FLOOR = 7
BITROUND_REF = "Kloewer et al. 2021, Nat. Comput. Sci., doi:10.1038/s43588-021-00156-2"
LOSSY_POLICY = (
    "Lossy compression by bit rounding (numcodecs BitRound, round to nearest) of the "
    "time-dependent variables: mantissa bits kept per variable = max(bits holding "
    "99.9 % of the real information (xbitinfo), "
    f"{KEEPBITS_FLOOR}), see the variable attribute bitround_keepbits; max relative "
    "error 2**-(keepbits+1). Static fields and variables without bitround_keepbits "
    f"are lossless. Method: {BITROUND_REF}."
)


@dataclass(frozen=True)
class Group:
    """One pyramid in the store, e.g. ``30min/mean``, with its time axis.

    The axis is regular from *start* to *end* (both included); time steps
    without a source file are written as NaN.
    """

    name: str
    level: int
    start: str = ""
    end: str = ""

    def __post_init__(self) -> None:
        """Check the frequency and method."""
        if self.frequency not in FREQUENCIES or self.method not in METHODS:
            raise ValueError(f"unknown group {self.name!r}")

    @property
    def method(self) -> str:
        """``mean``, ``point``, ``max``, ``min`` or ``sum``."""
        return self.name.rsplit("/", 1)[1]

    @property
    def frequency(self) -> str:
        """Frequency name (``30min``, ``1hr``, ``day``)."""
        return self.name.split("/")[-2]

    @property
    def path(self) -> str:
        """The frequency group above the method group (with a realm if coupled)."""
        return self.name.rsplit("/", 1)[0]

    @property
    def freq(self) -> str:
        """Pandas offset alias of the time step."""
        return FREQUENCIES[self.frequency][0]

    @property
    def resolution(self) -> str | None:
        """ISO 8601 duration of the time step (attribute ``time_resolution``)."""
        return FREQUENCIES[self.frequency][1]

    @property
    def time_units(self) -> str:
        """CF units of the stored time: ``<unit> since <first day> 00:00:00``."""
        import pandas as pd

        unit = FREQUENCIES[self.frequency][2]
        return f"{unit} since {pd.Timestamp(self.start):%Y-%m-%d} 00:00:00"

    @property
    def time_stamp(self) -> str:
        """Which point of the interval the time value marks."""
        return "point" if self.method == "point" else "start"

    @property
    def cell_methods(self) -> str:
        """CF cell_methods of the variables."""
        if self.frequency == "fx":
            return "area: mean"
        return f"time: {METHODS[self.method][1]} area: mean"

    def facets(self) -> dict[str, str]:
        """Freva facets of this group (CMIP6 style: ``1hrPt`` for points)."""
        if self.frequency == "fx":
            return {
                "frequency": "fx",
                "time_frequency": "fx",
                "cmor_table": "fx",
                "time_aggregation": "inst",
            }
        cmor = self.frequency + ("Pt" if self.method == "point" else "")
        return {
            "frequency": cmor,
            "time_frequency": cmor,
            "cmor_table": cmor,
            "time_aggregation": METHODS[self.method][0],
            "time_resolution": str(self.resolution),
        }


class SourceFile(NamedTuple):
    """One source file: where it comes from, where it is kept (below the cache)."""

    url: str
    path: str

    @property
    def local(self) -> bool:
        """A file on this machine, read in place and never deleted."""
        return not urlparse(self.url).scheme


def source_file(url: str) -> SourceFile:
    """Return *url* with its cache path ``<host>/<path>``; local files stay."""
    parts = urlparse(url)
    if not parts.scheme:
        return SourceFile(url, url)
    return SourceFile(url, f"{parts.netloc}/{parts.path.lstrip('/')}")


def _accepts(func: Callable[..., Any], name: str) -> bool:
    try:
        return name in inspect.signature(func).parameters
    except (TypeError, ValueError):
        return False


def load_module(folder: Path, cache: Path | None = None) -> ModuleType:
    """Import ``recipe.py`` of *folder* (once per process)."""
    name = f"recipe_{folder.resolve().name.replace('-', '_')}"
    if name in sys.modules:
        return sys.modules[name]
    if cache is not None:
        os.environ.setdefault("RECIPE_CACHE", str(cache))
    spec = importlib.util.spec_from_file_location(name, folder / "recipe.py")
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot import {folder / 'recipe.py'}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def read_recipe(folder: Path) -> dict[str, Any]:
    """Return the parsed ``recipe.toml`` of *folder*."""
    return tomllib.loads((folder / "recipe.toml").read_text("utf-8"))


def select(folder: Path, patterns: Sequence[str] = ()) -> list[str]:
    """Public paths of the stores whose path or name matches one of *patterns*.

    Without patterns: all stores of the recipe.
    """
    data = read_recipe(folder)
    paths = []
    for store in data.get("store", []):
        path = store_path(store)
        if not patterns or any(
            fnmatch.fnmatch(path, p) or fnmatch.fnmatch(str(store["name"]), p)
            for p in patterns
        ):
            paths.append(path)
    if not paths:
        raise SystemExit(f"{folder.name}: no store matches {list(patterns)}")
    return paths


class Store:
    """One ``[[store]]`` of a recipe, as the runner sees it.

    *folder* is the recipe folder, *path* the public path of the store
    (``store_path``), *work* the work dir (raw downloads in ``<work>/<recipe>/raw``,
    caches of the recipe in ``<work>/<recipe>/cache``).
    """

    def __init__(
        self, folder: str | Path, path: str, work: str | Path, time: str | None = None
    ) -> None:
        """Read the recipe and import its code.

        *time* is the only time step of groups without a range in ``[run.time]``.
        """
        self.folder = Path(folder).resolve()
        self.path = path
        self.work = Path(work)
        self.data = read_recipe(self.folder)
        stores = [s for s in self.data.get("store", []) if store_path(s) == path]
        if len(stores) != 1:
            raise SystemExit(f"{self.folder.name}: no store {path}")
        self.table: dict[str, Any] = stores[0]
        self.run: dict[str, Any] = run_options(self.data, self.table)
        self.recipe = str(self.data["recipe"]["name"])
        self.raw = self.work / self.recipe / "raw"
        self.cache = self.work / self.recipe / "cache"
        self.module = load_module(self.folder, self.cache)
        from . import download

        download.set_host_limits(self.run.get("host_limits", {}))
        level = int(self.table["finest_level"])
        times = self.run.get("time", {})
        levels = self.run.get("levels", {})
        self.groups: dict[str, Group] = {}
        for name in self.table["groups"]:
            if name == FX:
                continue  # written from the static fields of another group
            start, end = times.get(name) or (time, time) if time else times[name]
            finest = int(levels.get(name, level))
            self.groups[name] = Group(name, finest, str(start), str(end))
        self.level = level
        self.var_counts: dict[str, int] = {}

    def __reduce__(self) -> tuple[Any, ...]:
        """Pickle as the arguments only (the module is imported again)."""
        return (Store, (str(self.folder), self.path, str(self.work)))

    # --- what the recipe says ------------------------------------------------
    @property
    def name(self) -> str:
        """Short id for logs: the store name with its ``-wpN``."""
        return self.path.rsplit("/", 1)[1].removesuffix(".zarr")

    @property
    def store_table(self) -> dict[str, Any]:
        """The store's table with the merged ``run`` options, for the recipe."""
        return {**self.table, "run": self.run}

    @property
    def keepbits(self) -> dict[str, int]:
        """Mantissa bits kept per variable (bit rounding)."""
        return {str(k): int(v) for k, v in self.run.get("keepbits", {}).items()}

    @property
    def keepbits_default(self) -> int | None:
        """Bits for time-dependent variables not in ``keepbits``; None: lossless."""
        value = self.run.get("keepbits_default")
        return int(value) if value is not None else None

    @property
    def lossy(self) -> bool:
        """Whether any variable is rounded."""
        return bool(self.keepbits) or self.keepbits_default is not None

    @property
    def auth(self) -> str | None:
        """Login for downloads, None for anonymous."""
        value = self.run.get("auth")
        return str(value) if value else None

    @property
    def download_threads(self) -> int:
        """Parallel downloads per process."""
        return int(self.run.get("download_threads", 8))

    @property
    def task_workers(self) -> int:
        """Write tasks at once per process (threads)."""
        return int(self.run.get("task_workers", 1))

    @property
    def task_processes(self) -> int:
        """Processes per job, each with a contiguous part of the tasks."""
        return int(self.run.get("task_processes", 1))

    @property
    def task_steps(self) -> int:
        """Time steps per grid-doctor task."""
        return int(self.run.get("task_steps", 16))

    def shard_steps(self, level: int) -> int:
        """Time steps per shard at *level*; divides ``task_steps``."""
        steps = int(self.run.get("shard_steps", 16))
        if level >= self.level and "shard_steps_finest" in self.run:
            return int(self.run["shard_steps_finest"])
        return steps

    @property
    def template_start(self) -> str | None:
        """First time of the plan's template, if not the start of the group."""
        value = self.run.get("template_start")
        return str(value) if value else None

    @property
    def sparse_block(self) -> int | None:
        """Regional stores: the level of the blocks that are kept."""
        value = self.run.get("sparse_block_level")
        return int(value) if value is not None else None

    @property
    def min_level(self) -> int:
        """Coarsest stored level."""
        return self.sparse_block or 0

    @property
    def pyramid_reads_files(self) -> bool:
        """grid-doctor reads the weight file in every build (netCDF lock needed)."""
        return self.sparse_block is None

    @property
    def open_with_times(self) -> bool:
        """``open_files`` takes the times of the task."""
        return _accepts(self.module.open_files, "times")

    def check_vars(self, group: Group) -> tuple[str, ...]:
        """Variables of the global-mean check of *group*."""
        return tuple(self.run.get("check_vars", {}).get(group.name, ()))

    # --- attributes ----------------------------------------------------------
    def _facets(self, group: Group | None) -> dict[str, Any]:
        table = self.table
        facets = table["facets"]
        level_type = self.run.get("level_type", {})
        out: dict[str, Any] = {
            "project": table["kind"],
            "product": "gridded",
            "institute": facets["institute"],
            "model": facets["model"],
            "experiment": facets["experiment"],
        }
        for key in ("driving_model", "ensemble", "rcm_name", "rcm_version"):
            if key in facets:
                out[key] = facets[key]
        out |= {
            "realm": table["realm"],
            "data_type": facets.get("data_type")
            or DATA_TYPE_OF_KIND.get(table["kind"], "model"),
            "processing_level": "remapped",
            "format": "zarr",
            "level_type": level_type.get(group.name, facets["level_type"])
            if group is not None
            else facets["level_type"],
            "bbox": [float(v) for v in facets["bbox"]],
        }
        if "domain" in facets:
            out["domain"] = facets["domain"]
        if self.sparse_block is not None:
            out["grid_doctor_block_level"] = self.sparse_block
        return out

    def _attrs(self) -> dict[str, Any]:
        """Descriptive and licence attributes, with ``[run.attrs]`` applied."""
        recipe, source, licence = (
            self.data["recipe"],
            self.data["source"],
            self.data["licence"],
        )
        extra = dict(self.run.get("attrs", {}))
        provider = self.run.get("provider", source["institution"])
        derived = DERIVED.format(provider=provider)
        if self.run.get("derived_note"):
            derived += f" {self.run['derived_note']}"
        head = {
            "title": recipe["title"],
            "source": source["description"],
            "institution": f"Source: {source['institution']}; converted at DKRZ",
            "references": source["references"],
            "source_url": source["url"],
        }
        tail = {
            "license": licence["spdx"],
            "license_name": licence["name"],
            "license_url": licence["url"],
            "license_conditions": licence["conditions"],
            "citation": source["citation"],
            "source_doi": source.get("doi", ""),
            "derived_data": derived,
        }
        for part in (head, tail):
            for key in part:
                if key in extra:
                    part[key] = extra.pop(key)
        return {**head, **{k: v for k, v in extra.items()}, **tail}

    def store_attrs(
        self, group: Group | None = None, level: int | None = None
    ) -> dict[str, Any]:
        """Attributes of the root (no *group*), a group, or one level of a group.

        Every level carries the full set (licence, facets, time and grid facets),
        so an indexer that opens a single level finds everything it needs.
        """
        attrs = self._attrs()
        facets = self._facets(group)
        for key in ("project", "product"):
            if key in attrs:  # replaced in [run.attrs]
                facets[key] = attrs.pop(key)
        attrs |= facets
        attrs |= {
            "grid_label": "healpix",
            "version": f"wp{self.table['wp']}",
            "version_policy": VERSION_POLICY,
        }
        if self.lossy:
            attrs["lossy_compression"] = LOSSY_POLICY
        if group is not None:
            attrs.update(group.facets())
        if level is not None:
            domain = self.table.get("domain")
            attrs["grid_id"] = f"healpix_l{level}" + (f"_{domain}" if domain else "")
        return attrs

    # --- source data ---------------------------------------------------------
    def times(
        self, group: Group, start: str | None = None, days: float | None = None
    ) -> np.ndarray:
        """Return the time axis of *group*, or only *days* from *start* (tests)."""
        import pandas as pd

        times = pd.date_range(group.start, group.end, freq=group.freq)
        if start:
            times = times[times >= pd.Timestamp(start)]
        if days and len(times):
            times = times[times < times[0] + pd.Timedelta(days=days)]
        if len(times) == 0:
            raise ValueError(f"{self.name} {group.name}: no steps for {start} {days}")
        values: np.ndarray = times.values.astype("datetime64[ns]")
        return values

    def _call(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        if _accepts(func, "store"):
            kwargs["store"] = self.store_table
        return func(*args, **kwargs)

    def files(self, group: Group, times: np.ndarray) -> list[SourceFile]:
        """Return the source files holding *times* (in time order)."""
        import pandas as pd

        start = pd.Timestamp(times[0]).to_pydatetime()
        step = pd.tseries.frequencies.to_offset(group.freq)
        end = (pd.Timestamp(times[-1]) + step).to_pydatetime()
        urls = self._call(self.module.files, group.name, start, end)
        return [source_file(str(url)) for url in urls]

    def open(self, group: Group, paths: list[Path], times: np.ndarray) -> xr.Dataset:
        """Open the downloaded *paths* as one dataset on the source grid."""
        kwargs: dict[str, Any] = {}
        if self.open_with_times:
            kwargs["times"] = times
        names = [str(p) for p in paths]
        ds: xr.Dataset = self._call(self.module.open_files, names, group.name, **kwargs)
        return ds

    def fetch(self, url: str) -> str:
        """Download *url* into the cache (if not there) and return the local path."""
        from . import download

        file = source_file(url)
        if file.local:
            return file.url
        path = download.fetch(file.url, self.raw / file.path, self.auth)
        if path is None:
            raise FileNotFoundError(url)
        return str(path)

    def grid(self, group: Group, sample: xr.Dataset) -> xr.Dataset:
        """Return the source grid for the weights."""
        import xarray as xr

        hook = getattr(self.module, "grid", None)
        if hook is not None:
            grid: xr.Dataset = self._call(hook, group.name, sample, self.fetch)
            return grid
        return xr.Dataset(coords={c: sample[c] for c in ("lat", "lon")})

    def area(self, group: Group, sample: xr.Dataset) -> xr.DataArray:
        """Relative cell areas for the global-mean check."""
        import numpy as np
        import xarray as xr

        hook = getattr(self.module, "cell_area", None)
        if hook is not None:
            area: xr.DataArray = self._call(hook, group.name, sample, self.fetch)
            return area
        cos = cast("xr.DataArray", np.cos(np.deg2rad(sample["lat"])))
        return cos * xr.ones_like(sample["lon"])

    def pyramid(
        self,
        group: Group,
        source: xr.Dataset,
        weights_path: str,
        backend: str = "numba",
    ) -> dict[int, xr.Dataset]:
        """Return the pyramid of *source* (grid-doctor, or sparse if regional)."""
        if self.sparse_block is not None:
            from .sparse import SparseRemap

            remap = SparseRemap.get(
                weights_path, group.level, self.sparse_block, source
            )
            return remap.pyramid(source.load(), backend)
        from .healpix import build

        return build(group, source, weights_path, backend)
