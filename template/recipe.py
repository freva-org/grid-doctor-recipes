"""TODO: one line about the dataset.

A recipe only says where the source files are and how to open them. Remapping,
the pyramid, chunking, attributes and writing are the same for all datasets and
do not belong here.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import xarray as xr


def files(group: str, start: datetime, end: datetime) -> list[str]:
    """Return the source files for a group (e.g. ``1hr/mean``).

    ``start`` is included, ``end`` is not. Paths or URLs, sorted by time.
    """
    raise NotImplementedError


def open_files(paths: list[str], group: str) -> xr.Dataset:
    """Open source files, still on their own grid.

    - CMIP variable names and units (``pr`` in ``kg m-2 s-1``)
    - missing values as NaN, data as float32
    - ``time`` at the start of the interval for means
    - ``units``, ``long_name``, ``cell_methods`` and ``original_name`` on every
      variable, ``standard_name`` where one exists
    """
    raise NotImplementedError
