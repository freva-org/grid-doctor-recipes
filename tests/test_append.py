import json
import shutil
from pathlib import Path

import numpy as np
import pytest
import zarr

from recipe_tools.append import plan_append
from recipe_tools.cli import main

CELLS = {1: 48, 0: 12}


def write(path: Path, steps: int, *, attrs=None, value=None, **array) -> Path:
    """Write a small tree: 4 time steps per object, 2 per inner chunk."""
    root = zarr.open_group(path, mode="w", zarr_format=3, attributes={"version": "wp1"})
    root.attrs.update(attrs or {})
    for level, cells in CELLS.items():
        group = root.require_group(f"1hr/mean/level_{level:02d}")
        data = np.arange(steps * cells, dtype="f4").reshape(steps, cells)
        data[1, 0] = np.nan
        if value is not None:
            data[value[0], 1] = value[1]
        options = {
            "chunks": (2, 12),
            "shards": (4, cells),
            "fill_value": np.nan,
            "dimension_names": ("time", "cell"),
        } | array
        group.create_array("pr", data=data, **options)
        group.create_array(
            "time", data=np.arange(steps), chunks=(4,), dimension_names=("time",)
        )
        group.create_array(
            "cell", data=np.arange(cells), chunks=(cells,), dimension_names=("cell",)
        )
    zarr.consolidate_metadata(path)
    return path


def only_new(path: Path, first_object: int) -> Path:
    """Drop what a contributor does not need to stage."""
    for name in ("pr", "time"):
        for chunks in path.glob(f"1hr/mean/*/{name}/c"):
            for item in chunks.iterdir():
                if int(item.name) < first_object:
                    shutil.rmtree(item) if item.is_dir() else item.unlink()
    for chunks in path.glob("1hr/mean/*/cell/c"):
        shutil.rmtree(chunks)
    return path


@pytest.fixture
def published(tmp_path):
    return write(tmp_path / "published.zarr", 6)  # last object is half full


def plan(published, staged):
    return plan_append(str(published), str(staged))


def test_append(published, tmp_path):
    result = plan(published, only_new(write(tmp_path / "new.zarr", 13), 1))
    assert result.errors == []
    assert result.warnings == []
    assert "1hr/mean/level_01/pr/c/2/0" in result.new_chunks
    assert "1hr/mean/level_01/pr/c/1/0" in result.last_chunks
    assert not any("/c/0" in key for key in result.new_chunks + result.last_chunks)
    assert result.metadata[-1] == "zarr.json"


def test_copying_the_plan_gives_the_full_store(published, tmp_path):
    staged = only_new(write(tmp_path / "new.zarr", 13), 1)
    result = plan(published, staged)
    for key in result.new_chunks + result.last_chunks + result.metadata:
        target = published / key
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(staged / key, target)
    want = zarr.open_group(write(tmp_path / "full.zarr", 13), mode="r")
    got = zarr.open_group(published, mode="r")
    for level in CELLS:
        for name in ("pr", "time", "cell"):
            path = f"1hr/mean/level_{level:02d}/{name}"
            np.testing.assert_array_equal(got[path][:], want[path][:])


def test_full_copy_is_fine_too(published, tmp_path):
    result = plan(published, write(tmp_path / "new.zarr", 8))
    assert result.errors == []
    assert result.new_chunks == []
    assert not any("/c/0" in key for key in result.last_chunks)


@pytest.mark.parametrize("step", [0, 1, 5])
def test_changed_values_are_refused(published, tmp_path, step):
    result = plan(published, write(tmp_path / "new.zarr", 13, value=(step, 99.0)))
    assert any("already published" in error for error in result.errors)
    assert result.to_dict()["new_chunks"] == []


def test_filling_a_gap_is_refused(published, tmp_path):
    shutil.rmtree(published / "1hr/mean/level_01/pr/c/0")
    result = plan(published, write(tmp_path / "new.zarr", 13))
    assert any("already published" in error for error in result.errors)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"attrs": {"title": "new"}}, "attributes changed"),
        ({"chunks": (4, 12)}, "chunks, compression"),
        ({"compressors": None}, "chunks, compression"),
    ],
)
def test_other_changes_are_refused(published, tmp_path, change, message):
    result = plan(published, write(tmp_path / "new.zarr", 13, **change))
    assert any(message in error for error in result.errors), result.errors


def test_nothing_new_and_shorter(published, tmp_path):
    result = plan(published, write(tmp_path / "same.zarr", 6))
    assert any("nothing to append" in error for error in result.errors)
    result = plan(published, write(tmp_path / "short.zarr", 5))
    assert any("lost time steps" in error for error in result.errors)


def test_missing_last_chunk(published, tmp_path):
    result = plan(published, only_new(write(tmp_path / "new.zarr", 13), 2))
    assert any("last time chunk is missing" in error for error in result.errors)


def test_missing_new_chunk_warns(published, tmp_path):
    staged = write(tmp_path / "new.zarr", 13)
    shutil.rmtree(staged / "1hr/mean/level_01/pr/c/2")
    result = plan(published, staged)
    assert result.errors == []
    assert any("missing values" in warning for warning in result.warnings)


def test_new_variable_and_stray_file(published, tmp_path):
    staged = write(tmp_path / "new.zarr", 13)
    zarr.open_group(staged)["1hr/mean/level_01"].create_array("tas", data=np.zeros(3))
    zarr.consolidate_metadata(staged)
    (staged / "notes.txt").write_text("hi")
    (staged / "_grid_doctor").mkdir()
    (staged / "_grid_doctor" / "manifest.json").write_text("{}")
    errors = plan(published, staged).errors
    assert any("new group or variable" in error for error in errors)
    assert any("notes.txt" in error for error in errors)
    assert not any("_grid_doctor" in error for error in errors)


def test_time_must_go_on(published, tmp_path):
    staged = write(tmp_path / "new.zarr", 13)
    zarr.open_group(staged)["1hr/mean/level_01/time"][8:] = 0
    assert any("follow the old end" in e for e in plan(published, staged).errors)


def test_levels_must_have_the_same_length(published, tmp_path):
    staged = write(tmp_path / "new.zarr", 13)
    level = zarr.open_group(staged)["1hr/mean/level_00"]
    level["pr"].resize((12, 12))
    zarr.consolidate_metadata(staged)
    assert any("differ in time length" in e for e in plan(published, staged).errors)


def test_outdated_consolidated_metadata(published, tmp_path):
    staged = write(tmp_path / "new.zarr", 13)
    old = json.loads((published / "zarr.json").read_text())
    (staged / "zarr.json").write_text(json.dumps(old))
    assert any("outdated" in error for error in plan(published, staged).errors)
    old.pop("consolidated_metadata")
    (staged / "zarr.json").write_text(json.dumps(old))
    assert any("not consolidated" in error for error in plan(published, staged).errors)


def stations(path: Path, steps: dict[str, int], count: int = 5) -> Path:
    root = zarr.open_group(path, mode="w", zarr_format=3)
    for name, length in steps.items():
        group = root.require_group(name)
        data = np.arange(count * length, dtype="f4").reshape(count, length).T
        group.create_array(
            "tas", data=data, chunks=(4, 5), dimension_names=("time", "station")
        )
        group.create_array(
            "time", data=np.arange(length), chunks=(4,), dimension_names=("time",)
        )
    zarr.consolidate_metadata(path)
    return path


def test_stations(tmp_path):
    # Two methods of one frequency may differ in length.
    old = stations(tmp_path / "old.zarr", {"1hr/mean": 6, "1hr/point": 8})
    staged = tmp_path / "new.zarr"
    root = zarr.open_group(staged, mode="w", zarr_format=3)
    for name, length in {"1hr/mean": 9, "1hr/point": 12}.items():
        before = zarr.open_group(old, mode="r")[name]["tas"][:]
        data = np.ones((length, 5), dtype="f4")
        data[: len(before)] = before
        group = root.require_group(name)
        group.create_array(
            "tas", data=data, chunks=(4, 5), dimension_names=("time", "station")
        )
        group.create_array(
            "time", data=np.arange(length), chunks=(4,), dimension_names=("time",)
        )
    zarr.consolidate_metadata(staged)
    assert plan(old, staged).errors == []


def test_new_station_is_refused(tmp_path):
    old = stations(tmp_path / "old.zarr", {"day/mean": 6})
    staged = stations(tmp_path / "new.zarr", {"day/mean": 9}, count=6)
    assert any("other than time" in error for error in plan(old, staged).errors)


def test_cli(published, tmp_path, capsys):
    good = write(tmp_path / "good.zarr", 13)
    bad = write(tmp_path / "bad.zarr", 13, value=(0, 99.0))
    assert main(["check-append", str(published), str(good)]) == 0
    assert "ok:" in capsys.readouterr().out
    assert main(["check-append", str(published), str(bad)]) == 1
    assert "refused" in capsys.readouterr().out
    assert main(["check-append", "--json", str(published), str(good)]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
