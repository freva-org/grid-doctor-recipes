import copy
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from recipe_tools.cli import main
from recipe_tools.recipe import (
    check_change,
    check_recipe,
    finest_level,
    run_options,
    store_path,
)

ROOT = Path(__file__).parent.parent
EXAMPLE = ROOT / "tests" / "example" / "cmorph-cdr"


def toml() -> dict:
    return tomllib.loads((EXAMPLE / "recipe.toml").read_text())


def edited(tmp_path: Path, old: str, new: str) -> Path:
    folder = tmp_path / "cmorph-cdr"
    shutil.copytree(EXAMPLE, folder)
    path = folder / "recipe.toml"
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))
    return folder


def test_example_is_fine():
    report = check_recipe(EXAMPLE)
    assert report.errors == []
    assert report.warnings == []


def test_example_path():
    assert store_path(toml()["store"][0]) == (
        "observations/atmos/gridded/satellite/noaa-cpc/cmorph/cmorph-cdr-v1-0-wp1.zarr"
    )


@pytest.mark.parametrize(
    ("fields", "path"),
    [
        (
            {"kind": "reanalysis", "institute": "dwd", "product": "icon-dream"},
            "reanalysis/atmos/dwd/icon-dream/x-wp1.zarr",
        ),
        (
            {
                "kind": "regional",
                "project": "cordex",
                "domain": "ceu-3",
                "experiment": "evaluation",
            },
            "regional/atmos/cordex/ceu-3/evaluation/x-wp1.zarr",
        ),
        (
            {"kind": "global", "project": "nextgems", "experiment": "historical"},
            "global/atmos/nextgems/historical/x-wp1.zarr",
        ),
    ],
)
def test_paths(fields, path):
    assert store_path({"realm": "atmos", "name": "x", "wp": 1, **fields}) == path


@pytest.mark.parametrize(
    ("resolution", "level"), [(1.0, 6), (0.1, 9), (0.0727, 10), (0.117, 9)]
)
def test_finest_level(resolution, level):
    assert finest_level(resolution) == level


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('"cmorph-cdr-v1-0"', '"cmorph-cdr-v1.0"', "lowercase letters"),
        ('"cmorph-cdr-v1-0"', '"cmorph-cdr-v1-0-wp1"', "leave '-wpN' out"),
        ('realm = "atmos"', 'realm = "air"', "'realm' must be"),
        ('kind = "observations"', 'kind = "obs"', "'kind' must be"),
        ('product = "cmorph"\n', "", "need 'product'"),
        ('"30min/mean"', '"subhr/mean"', "not <frequency>/<method>"),
        ('"30min/mean"', '"atmos/30min/mean"', "coupled stores"),
        ("wp = 1", "wp = 2", "why wp2"),
        ("wp = 1", "wp = 0", "starts at 1"),
        ("bbox = [0.0,", "bbox = [0,", "4 floats"),
        ('spdx = "CC0-1.0"', 'spdx = ""', "is empty"),
        ('["octocat"]', '["TODO"]', "TODO left in line"),
        ("size_tb", "size_gb", "does not know 'size_gb'"),
        ('maintainers = ["octocat"]', "maintainers = []", "one maintainer"),
        ("schema = 1", "schema = [", "cannot read"),
    ],
)
def test_mistakes_are_found(tmp_path, old, new, message):
    report = check_recipe(edited(tmp_path, old, new))
    assert any(message in error for error in report.errors), report.errors


def in_situ(tmp_path: Path, **fields: str) -> Path:
    folder = edited(tmp_path, "resolution_deg = 0.0727\n", "")
    path = folder / "recipe.toml"
    text = path.read_text().replace("finest_level = 10\n", "")
    values = {"form": "in-situ", "platform": "station", **fields}
    text = text.replace('form = "gridded"', f'form = "{values["form"]}"')
    text = text.replace('"satellite"', f'"{values["platform"]}"')
    if "group" in fields:
        text = text.replace('"30min/mean", "mon/mean"', f'"{fields["group"]}"')
    path.write_text(text)
    return folder


def test_in_situ(tmp_path):
    folder = in_situ(tmp_path)
    assert check_recipe(folder).errors == []
    store = tomllib.loads((folder / "recipe.toml").read_text())["store"][0]
    assert store_path(store).startswith("observations/atmos/in-situ/station/")


def test_irregular_is_for_in_situ_only(tmp_path):
    folder = in_situ(tmp_path, platform="ship", group="irregular/point")
    assert check_recipe(folder).errors == []
    folder = edited(tmp_path / "b", '"30min/mean"', '"irregular/point"')
    assert any("irregular" in error for error in check_recipe(folder).errors)


def test_gridded_needs_level_and_resolution(tmp_path):
    errors = check_recipe(in_situ(tmp_path, form="gridded", platform="radar")).errors
    assert any("finest_level" in error for error in errors)
    assert any("resolution_deg" in error for error in errors)


def test_platform_must_fit_the_form(tmp_path):
    for form, platform in [("gridded", "ship"), ("in-situ", "satellite")]:
        folder = in_situ(tmp_path / form, form=form, platform=platform)
        errors = check_recipe(folder).errors
        assert any(f"'platform' for {form}" in error for error in errors)


def test_other_level_is_a_warning(tmp_path):
    report = check_recipe(edited(tmp_path, "finest_level = 10", "finest_level = 9"))
    assert report.errors == []
    assert len(report.warnings) == 1


def test_missing_function(tmp_path):
    folder = edited(tmp_path, "schema = 1", "schema = 1")
    (folder / "recipe.py").write_text("def files():\n    pass\n")
    assert any("open_files" in error for error in check_recipe(folder).errors)


def test_untouched_template_fails():
    errors = "\n".join(check_recipe(ROOT / "template").errors)
    for name in ("recipe.toml", "recipe.py", "README.md", "LICENSE-DATA.md"):
        assert f"{name}: TODO left" in errors


def published() -> dict:
    data = toml()
    data["store"][0]["published"] = True
    return data


def test_published_store_cannot_change():
    old = published()
    for key, value in {"finest_level": 9, "groups": ["1hr/mean"]}.items():
        new = copy.deepcopy(old)
        new["store"][0][key] = value
        assert check_change(old, new, False).errors


def test_published_store_cannot_go():
    old = published()
    assert check_change(old, {**old, "store": []}, False).errors
    bumped = copy.deepcopy(old)
    bumped["store"][0]["wp"] = 2  # replaced instead of added
    assert check_change(old, bumped, False).errors
    assert check_change(old, toml(), False).errors  # unpublished


def test_new_wp_next_to_old_is_fine():
    old = published()
    new = copy.deepcopy(old)
    new["store"].append({**old["store"][0], "wp": 2, "groups": ["1hr/mean"]})
    assert check_change(old, new, False).errors == []


def test_code_change_warns_only_when_published():
    assert check_change(published(), published(), True).warnings
    assert not check_change(toml(), toml(), True).warnings


def test_unpublished_store_may_change():
    new = toml()
    new["store"][0]["finest_level"] = 9
    assert check_change(toml(), new, True).errors == []


@pytest.fixture
def repo(tmp_path):
    shutil.copy(ROOT / "pyproject.toml", tmp_path)
    folder = tmp_path / "recipes" / "cmorph-cdr"
    shutil.copytree(EXAMPLE, folder)
    path = folder / "recipe.toml"
    path.write_text(path.read_text().replace("published = false", "published = true"))

    def git(*args):
        user = ["-c", "user.name=t", "-c", "user.email=t@example.org"]
        subprocess.run(["git", *user, *args], cwd=tmp_path, check=True)

    git("init", "-q", "-b", "main")
    git("add", ".")
    git("commit", "-qm", "base")
    return tmp_path


def test_cli(repo, capsys):
    args = ["check", "--root", str(repo), "--base", "main"]
    assert main(args) == 0
    path = repo / "recipes" / "cmorph-cdr" / "recipe.toml"
    path.write_text(path.read_text().replace("finest_level = 10", "finest_level = 9"))
    assert main(args) == 1
    assert "higher wp" in capsys.readouterr().out
    shutil.rmtree(path.parent)
    assert main(args) == 1
    assert "removed" in capsys.readouterr().out
    assert main([*args[:-1], "nope"]) == 2


def test_repository_passes():
    assert main(["check", "--root", str(ROOT)]) == 0


RUN = """
[run]
provider = "Example"
levels = { "mon/mean" = 8 }
task_workers = 4
keepbits = { pr = 7 }
check_vars = { "30min/mean" = ["pr"] }

[run.time]
"30min/mean" = ["1998-01-01T00:00", "2025-12-31T23:30"]
"mon/mean" = ["1998-01-01", "2025-12-01"]
"""


def with_run(tmp_path: Path) -> Path:
    folder = edited(tmp_path, "schema = 1", "schema = 1")
    path = folder / "recipe.toml"
    path.write_text(path.read_text() + RUN)
    return folder


def test_run_table_is_fine(tmp_path):
    report = check_recipe(with_run(tmp_path))
    assert report.errors == []
    assert report.warnings == []


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("task_workers = 4", "task_worker = 4", "does not know 'task_worker'"),
        ("task_workers = 4", "task_workers = 0", "at least 1"),
        ("task_workers = 4", "task_steps = 100", "multiple of 16"),
        ("task_workers = 4", "task_steps = 128\nshard_steps = 48", "divide"),
        ("pr = 7", "pr = 4", "7 to 23 bits"),
        ('"30min/mean" = ["pr"]', '"1hr/mean" = ["pr"]', "not a group"),
        ('["1998-01-01", "2025-12-01"]', '["1998-01-01"]', "two times"),
        ('["1998-01-01", "2025-12-01"]', '["2026-01-01", "2025-12-01"]', "ends before"),
        ('["1998-01-01", "2025-12-01"]', '["soon", "2025-12-01"]', "two times"),
        ('"mon/mean" = ["1998-01-01", "2025-12-01"]\n', "", "needs a time range"),
        ('provider = "Example"', 'auth = "password"', "'auth' must be one of"),
        ('provider = "Example"', 'template_start = "never"', "not a time"),
        ('provider = "Example"', "sparse_block_level = 11", "finer than"),
        ('levels = { "mon/mean" = 8 }', 'levels = { "mon/mean" = 11 }', "finer than"),
        (
            'levels = { "mon/mean" = 8 }',
            'levels = { "mon/mean" = "8" }',
            "HEALPix level",
        ),
        ('levels = { "mon/mean" = 8 }', 'levels = { "day/mean" = 8 }', "not a group"),
    ],
)
def test_run_mistakes_are_found(tmp_path, old, new, message):
    folder = edited(tmp_path, "schema = 1", "schema = 1")
    path = folder / "recipe.toml"
    assert old in RUN
    path.write_text(path.read_text() + RUN.replace(old, new))
    report = check_recipe(folder)
    assert any(message in error for error in report.errors), report.errors


def test_store_run_overrides_top(tmp_path):
    folder = edited(tmp_path, "schema = 1", "schema = 1")
    path = folder / "recipe.toml"
    text = path.read_text() + RUN.replace(
        '"mon/mean" = ["1998-01-01", "2025-12-01"]\n', ""
    )
    store = '[store.run.time]\n"mon/mean" = ["1998-01-01", "2025-12-01"]\n'
    text = text.replace("[store.facets]", store + "\n[store.facets]")
    path.write_text(text)
    assert check_recipe(folder).errors == []
    data = tomllib.loads(text)
    options = run_options(data, data["store"][0])
    assert set(options["time"]) == {"30min/mean", "mon/mean"}
    assert options["task_workers"] == 4


def test_sum_and_domain(tmp_path):
    folder = edited(tmp_path, '"30min/mean"', '"day/sum"')
    path = folder / "recipe.toml"
    path.write_text(
        path.read_text().replace(
            'level_type = "2d"', 'level_type = "2d"\ndomain = "CEU-3"'
        )
    )
    assert check_recipe(folder).errors == []


def test_data_type_is_optional(tmp_path):
    folder = edited(tmp_path, 'data_type = "observations"\n', "")
    assert check_recipe(folder).errors == []
