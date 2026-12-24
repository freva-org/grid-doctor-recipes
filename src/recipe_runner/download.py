"""Downloads over HTTP(S), with retries, size check and NASA Earthdata login.

Auth modes (``[run] auth``):

- none: anonymous.
- ``"earthdata"``: login with ``~/.netrc`` (machine urs.earthdata.nasa.gov,
  chmod 600) via the URS redirect; the session keeps the cookies, so only the
  first request per thread logs in.
- ``"earthdata-token"``: bearer token from ``$EARTHDATA_TOKEN`` or
  ``$EARTHDATA_TOKEN_FILE`` (default ``~/.edl_token``, chmod 600), sent only to
  ``*.nasa.gov`` hosts, also on redirects.

Credentials are never logged and never sent to other hosts.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlsplit

import requests

logger = logging.getLogger(__name__)

CHUNK = 4 * 2**20
TIMEOUT = 120  # s, per read
RETRIES = 8  # backoff 10 s .. 21 min (~42 min in all) for long runs
USER_AGENT = "waterpark-recipes-runner"


def _nasa(url: str) -> bool:
    return (urlparse(url).hostname or "").endswith(".nasa.gov")


class _TokenSession(requests.Session):
    """Adds the bearer token to requests to NASA hosts only, on every redirect."""

    def __init__(self, token: str) -> None:
        super().__init__()
        self._token = token

    def send(self, request: Any, **kwargs: Any) -> Any:  # noqa: D102
        if _nasa(str(request.url)):
            request.headers["Authorization"] = f"Bearer {self._token}"
        else:
            request.headers.pop("Authorization", None)
        return super().send(request, **kwargs)

    def rebuild_auth(self, prepared_request: Any, response: Any) -> None:  # noqa: D102
        prepared_request.headers.pop("Authorization", None)  # send() decides


def _earthdata_token() -> str | None:
    token = os.environ.get("EARTHDATA_TOKEN")
    if token:
        return token.strip()
    path = Path(os.environ.get("EARTHDATA_TOKEN_FILE", "~/.edl_token")).expanduser()
    if path.exists():
        if path.stat().st_mode & 0o077:
            raise PermissionError(f"{path} is readable by others: chmod 600 {path}")
        return path.read_text().strip()
    return None


_local = threading.local()


def session(auth: str | None) -> requests.Session:
    """One session per auth kind and thread (cookies for URS are kept in it)."""
    sessions: dict[str | None, requests.Session] = _local.__dict__.setdefault(
        "sessions", {}
    )
    if auth not in sessions:
        sessions[auth] = _new_session(auth)
    return sessions[auth]


def _new_session(auth: str | None) -> requests.Session:
    s: requests.Session
    if auth == "earthdata-token":
        token = _earthdata_token()
        if not token:
            raise PermissionError(
                "no Earthdata token ($EARTHDATA_TOKEN or ~/.edl_token)"
            )
        s = _TokenSession(token)
    elif auth == "earthdata":
        netrc = Path(os.environ.get("NETRC", "~/.netrc")).expanduser()
        if not netrc.exists():
            raise PermissionError(f"{netrc} missing: needed for the Earthdata login")
        if netrc.stat().st_mode & 0o077:
            raise PermissionError(f"{netrc} is readable by others: chmod 600 {netrc}")
        s = requests.Session()  # requests applies netrc on the redirect to URS
    elif auth is None:
        s = requests.Session()
    else:
        raise ValueError(f"unknown auth {auth!r}")
    s.headers["User-Agent"] = USER_AGENT
    return s


# at most this many simultaneous requests per process to a host ([run] host_limits)
_host_locks: dict[str, threading.BoundedSemaphore] = {}


def set_host_limits(limits: Mapping[str, int]) -> None:
    """Limit the parallel requests per host (bulk-download limits of servers)."""
    for host, number in limits.items():
        if host not in _host_locks:
            _host_locks[host] = threading.BoundedSemaphore(int(number))


def fetch(url: str, dest: Path, auth: str | None = None) -> Path | None:
    """Download *url* to *dest* unless it is there; None if the server has no file."""
    lock = _host_locks.get(urlsplit(url).hostname or "")
    if lock is None:
        return _fetch(url, dest, auth)
    with lock:
        return _fetch(url, dest, auth)


def _fetch(url: str, dest: Path, auth: str | None = None) -> Path | None:
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + f".part{os.getpid()}-{threading.get_ident()}")
    denied = 0
    for attempt in range(RETRIES):
        try:
            with session(auth).get(url, stream=True, timeout=TIMEOUT) as r:
                if r.status_code == 404:
                    logger.warning("not on the server: %s", url)
                    return None
                if r.status_code == 401 and auth in ("earthdata", "earthdata-token"):
                    # GES DISC rejects some token requests at random: retry
                    raise requests.HTTPError(f"401 for {url} (Earthdata; retried)")
                if r.status_code == 403 and auth == "earthdata" and denied < 3:
                    # ASDC refused single files with 403 for a moment; the same file
                    # worked later: new login session, retry
                    denied += 1
                    _local.__dict__.get("sessions", {}).pop(auth, None)
                    raise requests.HTTPError(f"403 for {url} (new session; retried)")
                if r.status_code in (401, 403):
                    raise PermissionError(
                        f"{r.status_code} for {url}: check the login ({auth})"
                    )
                r.raise_for_status()
                if "text/html" in r.headers.get("Content-Type", ""):
                    raise PermissionError(
                        f"got an HTML page for {url}: login redirect?"
                    )
                size = int(r.headers.get("Content-Length", -1))
                with open(part, "wb") as f:
                    for block in r.iter_content(CHUNK):
                        f.write(block)
            if size >= 0 and part.stat().st_size != size:
                raise OSError(f"{url}: got {part.stat().st_size} of {size} bytes")
            part.rename(dest)
            return dest
        except PermissionError:
            part.unlink(missing_ok=True)
            raise
        except (requests.RequestException, OSError) as error:
            part.unlink(missing_ok=True)
            wait = 10 * 2**attempt
            logger.warning(
                "%s (attempt %d), retry in %d s: %s", url, attempt + 1, wait, error
            )
            time.sleep(wait)
    raise OSError(f"{url}: failed after {RETRIES} attempts")
