"""Command line: ``recipes check``, ``card``, ``check-append``, ``run``."""

from __future__ import annotations

import argparse
import json
import subprocess  # noqa: S404
import sys
import tomllib
from pathlib import Path
from typing import Any

from .recipe import Report, check_change, check_recipe, published_paths


def _legacy(root: Path) -> set[str]:
    config = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))
    return set(config["tool"]["recipe_tools"]["legacy"])


def _git(root: Path, *args: str) -> str | None:
    result = subprocess.run(  # noqa: S603
        ["git", "-C", str(root), *args],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout if result.returncode == 0 else None


def _compare(root: Path, base: str, folder: Path) -> Report:
    """Compare a recipe with the base branch."""
    where = folder.relative_to(root).as_posix()
    old = _git(root, "show", f"{base}:{where}/recipe.toml")
    if old is None:
        return Report()
    try:
        new = tomllib.loads((folder / "recipe.toml").read_text("utf-8"))
    except (OSError, ValueError):
        return Report()  # reported by check_recipe
    code = _git(root, "show", f"{base}:{where}/recipe.py")
    path = folder / "recipe.py"
    changed = path.is_file() and code != path.read_text("utf-8")
    return check_change(tomllib.loads(old), new, changed)


def _removed(root: Path, base: str) -> list[str]:
    """Return errors for recipes with published stores that were deleted."""
    names = _git(root, "ls-tree", "-r", "--name-only", base, "recipes/") or ""
    errors = []
    for name in names.splitlines():
        if not name.endswith("/recipe.toml") or (root / name).exists():
            continue
        old = tomllib.loads(_git(root, "show", f"{base}:{name}") or "")
        for path in published_paths(old):
            errors.append(f"{name}: removed, but {path} is published")
    return errors


def _check(root: Path, base: str | None) -> int:
    legacy = _legacy(root)
    failed = False
    if base is not None:
        if _git(root, "rev-parse", "--verify", f"{base}^{{commit}}") is None:
            print(f"error: git does not know '{base}'")
            return 2
        for error in _removed(root, base):
            failed = True
            print(f"error: {error}")
    folders = sorted(path for path in (root / "recipes").iterdir() if path.is_dir())
    for folder in folders:
        if folder.name in legacy:
            print(f"{folder.name}: old format, not checked")
            continue
        report = check_recipe(folder)
        if base is not None:
            change = _compare(root, base, folder)
            report.errors += change.errors
            report.warnings += change.warnings
        failed |= bool(report.errors)
        print(f"{folder.name}: {'failed' if report.errors else 'ok'}")
        for error in report.errors:
            print(f"  error: {error}")
        for warning in report.warnings:
            print(f"  warning: {warning}")
    return int(failed)


def _options(url: str, endpoint: str | None) -> dict[str, Any]:
    if not url.startswith("s3://"):
        return {}
    return {"client_kwargs": {"endpoint_url": endpoint}} if endpoint else {}


def _check_append(args: argparse.Namespace) -> int:
    from .append import plan_append  # needs zarr, which 'check' does not

    plan = plan_append(
        args.published,
        args.staged,
        _options(args.published, args.published_endpoint),
        _options(args.staged, args.staged_endpoint),
    )
    if args.json:
        print(json.dumps(plan.to_dict(), indent=2))
        return int(not plan.ok)
    for error in plan.errors:
        print(f"error: {error}")
    for warning in plan.warnings:
        print(f"warning: {warning}")
    if plan.ok:
        print(
            f"ok: {len(plan.new_chunks)} new objects, "
            f"{len(plan.last_chunks)} last time chunks to extend, "
            f"{len(plan.metadata)} metadata files to write last"
        )
    else:
        print("refused: publish this as a new store with a higher wp, or fix it")
    return int(not plan.ok)


def main(argv: list[str] | None = None) -> int:
    """Run the command line."""
    parser = argparse.ArgumentParser(prog="recipes", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="check all recipes")
    check.add_argument("--root", type=Path, default=Path())
    check.add_argument("--base", help="git ref to compare with, e.g. origin/main")
    append = commands.add_parser(
        "check-append", help="check that staged data only appends"
    )
    append.add_argument("published", help="path or s3:// URL of the published store")
    append.add_argument("staged", help="path or s3:// URL of the staged store")
    append.add_argument("--published-endpoint")
    append.add_argument("--staged-endpoint")
    append.add_argument("--json", action="store_true", help="print the copy plan")
    from recipe_runner import card

    card.add_arguments(
        commands.add_parser(
            "card", help="draw the picture for the website (needs the 'card' extra)"
        )
    )
    run = commands.add_parser(
        "run", help="convert a recipe (needs the 'run' extra and grid-doctor)"
    )
    from recipe_runner.cli import add_commands

    add_commands(run.add_subparsers(dest="step", required=True))
    args = parser.parse_args(argv)
    if args.command == "check":
        return _check(args.root.resolve(), args.base)
    if args.command == "card":
        return card.main(args)
    if args.command == "run":
        from recipe_runner.cli import run as run_step

        return run_step(args)
    return _check_append(args)


if __name__ == "__main__":
    sys.exit(main())
