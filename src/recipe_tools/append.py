"""Decide whether staged data only appends to a published store.

The staged store holds the new objects, the last (partly filled) time chunk of
each array, and the new metadata. The result is a plan: the exact objects to
copy, in a safe order. Objects that are already published are never part of the
plan, except the last time chunk, which must agree with the published values.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

import fsspec
import numpy as np
import zarr

TIME = "time"
# Bookkeeping of grid-doctor, not part of the data.
STATE_DIR = "_grid_doctor/"


@dataclass
class Plan:
    """Objects to copy, and the reasons why this is not allowed."""

    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    new_chunks: list[str] = field(default_factory=list)
    last_chunks: list[str] = field(default_factory=list)
    metadata: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Whether the data may be published."""
        return not self.errors

    def to_dict(self) -> dict[str, object]:
        """Return the plan as plain data; without a copy list if refused."""
        plan = asdict(self) | {"ok": self.ok}
        if not self.ok:
            plan |= {"new_chunks": [], "last_chunks": [], "metadata": []}
        return plan


class _Store:
    """A Zarr v3 tree and the names of all its objects."""

    def __init__(self, url: str, options: Mapping[str, Any] | None) -> None:
        opts = dict(options or {})
        fs, root = fsspec.core.url_to_fs(url, **opts)
        root = root.rstrip("/")
        self.keys = {key[len(root) + 1 :] for key in fs.find(root)}
        self.root = self._open(url, opts, consolidated=False)
        # What readers see: one file at the root that lists everything.
        reader = self._open(url, opts, consolidated=None)
        self.consolidated = reader.metadata.consolidated_metadata
        self.nodes: dict[str, Any] = {"": self.root}
        self.nodes.update(self.root.members(max_depth=None))
        self.arrays = {
            path: node for path, node in self.nodes.items() if hasattr(node, "shape")
        }

    @staticmethod
    def _open(url: str, opts: dict[str, Any], consolidated: bool | None) -> Any:
        return zarr.open_group(
            url,
            mode="r",
            zarr_format=3,
            use_consolidated=consolidated,
            storage_options=opts or None,
        )


def _layout(array: Any) -> dict[str, Any]:
    """Return everything about an array that must not change, but its shape."""
    layout: dict[str, Any] = array.metadata.to_dict()
    for key in ("shape", "attributes", "consolidated_metadata"):
        layout.pop(key, None)
    return layout


def _time_axis(array: Any) -> int | None:
    names = array.metadata.dimension_names or ()
    return names.index(TIME) if TIME in names else None


def _unit(array: Any) -> tuple[int, ...]:
    """Return the shape of one stored object."""
    return tuple(array.shards or array.chunks)


def _same(old: Any, new: Any, region: tuple[slice, ...]) -> bool:
    a, b = np.asarray(old[region]), np.asarray(new[region])
    return np.array_equal(a, b, equal_nan=a.dtype.kind in "fc")


def _index(key: str, array: Any) -> tuple[int, ...] | None:
    """Return the chunk index of an object name below its array."""
    encoding = array.metadata.chunk_key_encoding.to_dict()
    if encoding["name"] != "default":
        return None
    parts = key.split(encoding["configuration"]["separator"])
    if parts[0] != "c" or not all(part.isdecimal() for part in parts[1:]):
        return None
    index = tuple(int(part) for part in parts[1:])
    return index if len(index) == len(array.shape) else None


def _check_nodes(old: _Store, new: _Store, plan: Plan) -> None:
    for path in sorted(old.nodes.keys() - new.nodes.keys()):
        plan.errors.append(f"{path}: missing in the staged store")
    for path in sorted(new.nodes.keys() - old.nodes.keys()):
        plan.errors.append(f"{path}: new group or variable, this needs a new wp")
    for path in sorted(old.nodes.keys() & new.nodes.keys()):
        if (path in old.arrays) != (path in new.arrays):
            plan.errors.append(f"{path}: group in one store, array in the other")
            continue
        if old.nodes[path].attrs.asdict() != new.nodes[path].attrs.asdict():
            plan.errors.append(f"{path or 'root'}: attributes changed")


def _check_shape(path: str, old: Any, new: Any) -> str | None:
    # Compared as text, because a NaN fill value is not equal to itself.
    if repr(_layout(old)) != repr(_layout(new)):
        return f"{path}: type, chunks, compression or dimensions changed"
    axis = _time_axis(old)
    for dim, (before, after) in enumerate(zip(old.shape, new.shape, strict=True)):
        if dim == axis and after < before:
            return f"{path}: lost time steps ({before} -> {after})"
        if dim != axis and after != before:
            return f"{path}: size changed in a dimension other than time"
    return None


def _check_objects(path: str, old: _Store, new: _Store, plan: Plan) -> None:
    before, after = old.arrays[path], new.arrays[path]
    unit, axis = _unit(before), _time_axis(before)
    end = before.shape[axis] if axis is not None else 0
    grown = axis is not None and after.shape[axis] > end
    grid = tuple(math.ceil(n / size) for n, size in zip(after.shape, unit, strict=True))
    prefix = f"{path}/"
    staged_new = 0

    for key in sorted(k for k in new.keys if k.startswith(prefix)):
        if key == f"{prefix}zarr.json":
            continue
        index = _index(key[len(prefix) :], before)
        if index is None or any(i >= n for i, n in zip(index, grid, strict=True)):
            plan.errors.append(f"{key}: does not belong to the array")
            continue
        if axis is not None and index[axis] * unit[axis] >= end:
            plan.new_chunks.append(key)
            staged_new += 1
            continue
        # Holds published values. They have to be the same.
        region = tuple(
            slice(i * size, min((i + 1) * size, n))
            for i, size, n in zip(index, unit, before.shape, strict=True)
        )
        if not _same(before, after, region):
            plan.errors.append(f"{key}: changes values that are already published")
        elif grown and axis is not None and (index[axis] + 1) * unit[axis] > end:
            plan.last_chunks.append(key)

    if not grown or axis is None:
        return
    others = math.prod(n for dim, n in enumerate(grid) if dim != axis)
    expected = (grid[axis] - math.ceil(end / unit[axis])) * others
    if staged_new < expected:
        plan.warnings.append(
            f"{path}: {expected - staged_new} of {expected} new chunks are not "
            "there and will read as missing values"
        )
    if end % unit[axis]:
        # The last published chunk has room left, which the new steps fill.
        last = end // unit[axis]
        ranges = [[last] if dim == axis else range(n) for dim, n in enumerate(grid)]
        separator = before.metadata.chunk_key_encoding.to_dict()["configuration"][
            "separator"
        ]
        for index in itertools.product(*ranges):
            key = prefix + separator.join(["c", *map(str, index)])
            if key not in new.keys and key in old.keys:
                plan.errors.append(f"{key}: last time chunk is missing")


def _check_time(old: _Store, new: _Store, usable: set[str], plan: Plan) -> bool:
    """Check that time goes on after the old end, equally for all levels."""
    grown = False
    lengths: dict[str, set[int]] = {}
    for path in sorted(usable):
        before, after = old.arrays[path], new.arrays[path]
        axis = _time_axis(before)
        if axis is None:
            continue
        group = path.rpartition("/")[0]
        if group.rpartition("/")[2].startswith("level_"):
            group = group.rpartition("/")[0]
        lengths.setdefault(group, set()).add(after.shape[axis])
        grown |= after.shape[axis] > before.shape[axis]
        if path.rpartition("/")[2] == TIME and after.ndim == 1:
            end = before.shape[0]
            values = np.concatenate(
                [np.asarray(before[max(end - 1, 0) :]), np.asarray(after[end:])]
            )
            if not bool(np.all(values[1:] > values[:-1])):
                plan.errors.append(f"{path}: new time steps must follow the old end")
    for group, sizes in lengths.items():
        if len(sizes) > 1:
            plan.errors.append(f"{group}: levels or variables differ in time length")
    return grown


def _check_consolidated(new: _Store, plan: Plan) -> None:
    consolidated = new.consolidated
    if consolidated is None:
        plan.errors.append("root: metadata is not consolidated")
        return
    listed = consolidated.flattened_metadata
    if listed.keys() != new.nodes.keys() - {""}:
        plan.errors.append("root: consolidated metadata lists other groups or arrays")
        return
    for path, node in new.nodes.items():
        if not path:
            continue
        a, b = listed[path].to_dict(), node.metadata.to_dict()
        # Groups may carry consolidated metadata of their own.
        a.pop("consolidated_metadata", None)
        b.pop("consolidated_metadata", None)
        # Compared as text, because a NaN fill value is not equal to itself.
        if repr(a) != repr(b):
            plan.errors.append(f"root: consolidated metadata of {path} is outdated")


def plan_append(
    published: str,
    staged: str,
    published_options: Mapping[str, Any] | None = None,
    staged_options: Mapping[str, Any] | None = None,
) -> Plan:
    """Compare a staged store with the published one and plan the copy."""
    plan = Plan()
    old, new = _Store(published, published_options), _Store(staged, staged_options)
    _check_nodes(old, new, plan)

    usable = set()
    for path in sorted(old.arrays.keys() & new.arrays.keys()):
        problem = _check_shape(path, old.arrays[path], new.arrays[path])
        if problem:
            plan.errors.append(problem)
        else:
            usable.add(path)
            _check_objects(path, old, new, plan)
    if usable and not _check_time(old, new, usable, plan):
        plan.errors.append("nothing to append: no new time steps")
    _check_consolidated(new, plan)

    known = tuple(f"{path}/" for path in new.arrays)
    metadata = {f"{path}/zarr.json" if path else "zarr.json" for path in new.nodes}
    for key in sorted(new.keys - metadata):
        if not key.startswith((STATE_DIR, *known)):
            plan.errors.append(f"{key}: unknown file")
    # Deepest first, so the root, which readers open, changes last.
    plan.metadata = sorted(metadata, key=lambda key: (-key.count("/"), key))
    return plan
