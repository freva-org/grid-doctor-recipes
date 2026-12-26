"""How a dataset looks on the website: the ``[display]`` table of a recipe.

Everything in it is optional. ``check_display`` finds mistakes without running
the recipe; ``recipes card`` (``recipe_runner.card``) draws the picture.
"""

from __future__ import annotations

import struct
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .recipe import FX, Report, _is_time, _keys, is_gridded, run_options, store_path

CARD = "card.webp"
SIZE = (800, 450)  # pixels
CARD_BYTES = 300_000
SUMMARY = 300  # characters
DAILY = ("day", "mon", "yr")


@dataclass(frozen=True)
class Style:
    """Colours of a picture and the unit it is drawn in.

    *scale* and *offset* turn the CMIP unit into *unit*. *limits* are the
    values of the first and last colour; None: taken from the data. *gamma*
    below 1 gives small values more of the colours.
    """

    unit: str
    colours: tuple[tuple[float, str], ...]
    variables: tuple[str, ...] = ()  # drawn like this if no style is given
    limits: tuple[float, float] | None = None
    scale: float = 1.0
    offset: float = 0.0
    gamma: float = 1.0


def _even(*colours: str) -> tuple[tuple[float, str], ...]:
    return tuple((n / (len(colours) - 1), c) for n, c in enumerate(colours))


# "rain" is in mm/h; for daily and longer steps see style_for.
STYLES = {
    "rain": Style(
        "mm/h",
        (
            (0.0, "#1b6ca800"),
            (0.08, "#2b8cc4b0"),
            (0.3, "#35c4d7"),
            (0.55, "#f4e04d"),
            (0.8, "#f0702d"),
            (1.0, "#d81e5b"),
        ),
        ("pr", "prc", "prsn"),
        (0.2, 30.0),
        scale=3600.0,
        gamma=0.6,
    ),
    "temperature": Style(
        "degC",
        _even(
            *("#5e4fa2", "#3288bd", "#66c2a5", "#abdda4", "#e6f598", "#ffffbf"),
            *("#fee08b", "#fdae61", "#f46d43", "#d53e4f", "#9e0142"),
        ),
        ("tas", "tasmax", "tasmin", "ts", "tos", "ta"),
        offset=-273.15,
    ),
    "wind": Style(
        "m/s",
        _even("#0d2136", "#17496b", "#1f8a9e", "#7fd6b5", "#f7f3c4", "#ff9d5c"),
        ("uas", "sfcWind", "ua", "wsgsmax"),
        (0.0, 22.0),
    ),
    "sunlight": Style(
        "W/m2",
        _even("#0a1826", "#1d3a5c", "#5b6f8f", "#c9b48a", "#f8dc8c", "#fffbe6"),
        ("rsds", "rsdt"),
        (0.0, 950.0),
    ),
    # Little heat leaves the earth where clouds are high and cold: white.
    "clouds": Style(
        "W/m2",
        _even("#ffffff", "#b9d3e6", "#4f86b3", "#1c4468", "#c4713a", "#ffd08a"),
        ("rlut",),
        (130.0, 370.0),
    ),
    "plain": Style("", _even("#440154", "#3b528b", "#21918c", "#5ec962", "#fde725")),
}


def style_for(name: str | None, variable: str, group: str) -> Style:
    """Return the style called *name*, else the one that fits *variable*."""
    if name is None:
        fits = (key for key, style in STYLES.items() if variable in style.variables)
        name = next(fits, "plain")
    style = STYLES[name]
    if name == "rain" and group.split("/")[-2] in DAILY:
        return Style(
            "mm/day", style.colours, limits=(1.0, 90.0), scale=86400.0, gamma=0.75
        )
    return style


def picture_store(data: Mapping[str, Any]) -> dict[str, Any]:
    """Return the ``[[store]]`` the picture shows.

    The one named in ``[display.picture]`` (``name``, or ``experiment/name`` if
    several have it), else the first; of several conversions the newest.
    Raises ``ValueError``.
    """

    def base(store: dict[str, Any]) -> str:
        return store_path(store).rsplit("-wp", 1)[0]

    stores = [s for s in data.get("store", []) if isinstance(s, dict) and is_gridded(s)]
    wanted = _picture(data).get("store")
    if wanted is not None:
        stores = [s for s in stores if base(s).endswith(f"/{wanted}")]
        if not stores:
            raise ValueError(f"no gridded store is called '{wanted}'")
        if len({base(s) for s in stores}) > 1:
            raise ValueError(f"several stores are called '{wanted}': say which one")
    if not stores:
        raise ValueError("there is no gridded store to draw")
    same = [s for s in stores if base(s) == base(stores[0])]
    return max(same, key=lambda s: int(s["wp"]))


def _picture(data: Mapping[str, Any]) -> dict[str, Any]:
    display = data.get("display", {})
    picture = display.get("picture", {}) if isinstance(display, dict) else {}
    return picture if isinstance(picture, dict) else {}


def picture_group(data: Mapping[str, Any], store: Mapping[str, Any]) -> str:
    """Return the group the picture shows: as named, else the first."""
    groups = [str(g) for g in store["groups"] if g != FX]
    group = _picture(data).get("group", groups[0] if groups else None)
    if group not in groups:
        raise ValueError(f"'{group}' is not a group with time steps of the store")
    return str(group)


def card_size(path: Path) -> tuple[int, int] | None:
    """Width and height of a WebP file; None if it is not one."""
    head = path.read_bytes()[:30]
    if len(head) < 30 or head[:4] != b"RIFF" or head[8:12] != b"WEBP":
        return None
    if head[12:16] == b"VP8 ":
        width, height = struct.unpack("<HH", head[26:30])
        return width & 0x3FFF, height & 0x3FFF
    if head[12:16] == b"VP8L":
        bits = int.from_bytes(head[21:25], "little")
        return (bits & 0x3FFF) + 1, (bits >> 14 & 0x3FFF) + 1
    if head[12:16] == b"VP8X":
        return (
            int.from_bytes(head[24:27], "little") + 1,
            int.from_bytes(head[27:30], "little") + 1,
        )
    return None


def _numbers(value: object, count: int) -> bool:
    return (
        isinstance(value, list)
        and len(value) == count
        and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value)
    )


def _check_view(picture: Mapping[str, Any], spot: str, report: Report) -> None:
    view = picture.get("view", "globe")
    if _numbers(view, 4):
        west, east, south, north = view
        if not (-180 <= west < east <= 360 and -90 <= south < north <= 90):
            report.errors.append(
                f"[{spot}] 'view' needs lon min < lon max, lat min < lat max"
            )
        if "centre" in picture:
            report.errors.append(f"[{spot}] 'centre' is only for view = \"globe\"")
    elif view != "globe":
        report.errors.append(
            f"[{spot}] 'view' is \"globe\" or [lon min, lon max, lat min, lat max]"
        )
    centre = picture.get("centre", [0, 0])
    if not _numbers(centre, 2) or not (
        -180 <= centre[0] <= 360 and -90 <= centre[1] <= 90
    ):
        report.errors.append(f"[{spot}] 'centre' needs [lon, lat]")


def _check_picture(data: Mapping[str, Any], picture: object, report: Report) -> None:
    spot = "display.picture"
    if not isinstance(picture, dict):
        report.errors.append(f"[{spot}] must be a table")
        return
    optional = {
        *("store", "group", "variable", "time", "view", "centre", "style", "range"),
    }
    _keys(picture, spot, {}, optional, report)
    names = picture.get("variable", "")
    if not isinstance(names, str) and not (
        isinstance(names, list)
        and len(names) == 2
        and all(isinstance(name, str) for name in names)
    ):
        report.errors.append(
            f"[{spot}] 'variable' is one name, or the two components of the wind"
        )
    if picture.get("style", "plain") not in STYLES:
        report.errors.append(f"[{spot}] 'style' must be one of {', '.join(STYLES)}")
    limits = picture.get("range", [0, 1])
    if not _numbers(limits, 2) or limits[0] >= limits[1]:
        report.errors.append(f"[{spot}] 'range' needs two numbers, the smaller first")
    _check_view(picture, spot, report)
    try:
        store = picture_store(data)
        group = picture_group(data, store)
    except (KeyError, TypeError, ValueError) as error:
        report.errors.append(f"[{spot}] {error}")
        return
    if "time" not in picture:
        return
    if not _is_time(picture["time"]):
        report.errors.append(f"[{spot}] 'time' is not a time")
        return
    span = run_options(data, store).get("time", {})
    span = span.get(group) if isinstance(span, dict) else None
    if isinstance(span, list) and len(span) == 2 and all(map(_is_time, span)):
        when = datetime.fromisoformat(picture["time"])
        first, last = map(datetime.fromisoformat, span)
        if not first <= when < last + timedelta(days=31 if "mon" in group else 1):
            report.errors.append(
                f"[{spot}] 'time' is outside the time range of '{group}'"
            )


def check_display(data: Mapping[str, Any], folder: Path, report: Report) -> None:
    """Check the ``[display]`` table and ``card.webp`` of a recipe."""
    display = data.get("display")
    if display is not None:
        optional = {"title", "summary", "docs", "picture"}
        _keys(display, "display", {}, optional, report)
    if isinstance(display, dict):
        for key in ("title", "summary", "docs"):
            value = display.get(key, "-")
            if not isinstance(value, str) or not value.strip():
                report.errors.append(f"[display] '{key}' must be a text")
        if len(str(display.get("summary", ""))) > SUMMARY:
            report.errors.append(
                f"[display] 'summary' is longer than {SUMMARY} characters"
            )
        if not str(display.get("docs", "https://")).startswith("https://"):
            report.errors.append("[display] 'docs' must be an https:// address")
        if "picture" in display:
            _check_picture(data, display["picture"], report)
    card = folder / CARD
    if not card.is_file():
        report.warnings.append(
            f"no {CARD}: the website shows the dataset without a picture. "
            f"Draw it with `just card {folder.name}`"
        )
    elif card_size(card) != SIZE:
        report.errors.append(f"{CARD} must be a WebP of {SIZE[0]} x {SIZE[1]} pixels")
    elif card.stat().st_size > CARD_BYTES:
        report.errors.append(f"{CARD} is larger than {CARD_BYTES // 1000} kB")
