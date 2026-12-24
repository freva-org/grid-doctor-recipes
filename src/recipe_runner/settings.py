"""Store layout shared by all recipes, where stores go, logging.

Layout (docs/store-rules.md): Zarr v3, sharded, float32; chunks CHUNK_TIME x
CHUNK_CELL (4 MiB), shards grown along the cells up to SHARD_MIB; nested
HEALPix on WGS 84; conservative remapping; one tree per store with one group
per frequency and method (``30min/mean/level_10``).

Nothing here names a bucket or a personal path. Where a store goes comes from
the command line or the environment:

- ``WATERPARK_ROOT``: root of the public paths, a directory or ``s3://bucket[/prefix]``
- ``WATERPARK_BUCKET``: if ``WATERPARK_ROOT`` is not set, the root is
  ``s3://$WATERPARK_BUCKET`` (a prefix may follow the bucket: ``bucket/prefix``)
- ``WATERPARK_S3_ENDPOINT``: S3 endpoint (default https://s3.dkrz.cloud)
- ``WATERPARK_S3_PROFILE``: profile in the AWS config; without it the usual
  AWS variables and files are used
- ``WATERPARK_WORK``: work dir (raw downloads, caches), if ``--work`` is not given
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# netCDF-C/HDF5 are not thread-safe: every netCDF read of a process holds it
NETCDF_LOCK = threading.RLock()

METHOD = "conservative"
ELLIPSOID = "WGS84"
CHUNK_TIME = 16
CHUNK_CELL = 4**8
SHARD_MIB = 32
BYTES = 4  # float32
LEVEL_NAME = "level_{level:02d}"
MIN_VALID_FRACTION = 0.5
DEFAULT_ENDPOINT = "https://s3.dkrz.cloud"


def default_root() -> str | None:
    """Root of the public paths from the environment, None if not set."""
    root = os.environ.get("WATERPARK_ROOT")
    if root:
        return root.rstrip("/")
    bucket = os.environ.get("WATERPARK_BUCKET")
    return f"s3://{bucket.strip('/')}" if bucket else None


def s3_options() -> dict[str, Any]:
    """Return options for s3fs and fsspec (credentials stay in the environment)."""
    options: dict[str, Any] = {
        "endpoint_url": os.environ.get("WATERPARK_S3_ENDPOINT", DEFAULT_ENDPOINT)
    }
    profile = os.environ.get("WATERPARK_S3_PROFILE")
    if profile:
        options["profile"] = profile
    return options


@dataclass(frozen=True)
class Target:
    """Where a store goes: a local directory or an s3:// URL."""

    url: str

    @classmethod
    def resolve(cls, store_path: str, root: str | None, target: str | None) -> Target:
        """*target* as given, else *root* (or the environment) and the public path."""
        if target:
            return cls(target.rstrip("/"))
        root = root or default_root()
        if not root:
            raise SystemExit(
                "no target: give --root or --target, or set WATERPARK_ROOT "
                "or WATERPARK_BUCKET"
            )
        return cls(f"{root.rstrip('/')}/{store_path}")

    @property
    def is_s3(self) -> bool:
        """Whether the store is on S3."""
        return self.url.startswith("s3://")

    @property
    def s3_options(self) -> dict[str, Any] | None:
        """For grid-doctor (s3fs.S3FileSystem kwargs) and as fsspec storage_options."""
        return s3_options() if self.is_s3 else None

    def join(self, *parts: str) -> str:
        """URL of a group below the store root."""
        return "/".join([self.url, *(p.strip("/") for p in parts if p)])

    def zarr_store(self, *parts: str) -> Any:
        """Return a zarr store (or local path) for zarr.open_group."""
        url = self.join(*parts)
        if not self.is_s3:
            return url
        import zarr

        return zarr.storage.FsspecStore.from_url(url, storage_options=self.s3_options)


def work_dir(work: str | None) -> Path:
    """Return the work dir: *work*, else ``$WATERPARK_WORK``; no default."""
    path = work or os.environ.get("WATERPARK_WORK")
    if not path:
        raise SystemExit("no work dir: give --work or set WATERPARK_WORK")
    return Path(path)


def setup_logging() -> None:
    """grid-doctor's logging (warnings), ours at INFO.

    gd.setup_logging sets the level of every existing logger, so ours are reset
    after it.
    """
    import logging
    import warnings

    import grid_doctor as gd

    gd.setup_logging()
    for name in list(logging.root.manager.loggerDict):
        if name == "recipe_runner" or name.startswith("recipe_runner."):
            logging.getLogger(name).setLevel(logging.INFO)
    logging.getLogger("recipe_runner").setLevel(logging.INFO)
    warnings.filterwarnings("ignore", message="Consolidated metadata")
    warnings.filterwarnings(
        "ignore", message="Object at _grid_doctor is not recognized"
    )
