from __future__ import annotations

import asyncio
import tempfile
import threading
from pathlib import Path

import pytest

from src.adapters.temp_workspace import TempWorkspace


@pytest.fixture
def temp_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    return tmp_path


def _left_files(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir())


def _source_file(temp_root: Path) -> str:
    source = temp_root / "upload.zip"
    source.write_bytes(b"zip")
    return str(source)


def test_workspace_creates_its_folder_under_the_temp_root(temp_root: Path) -> None:
    # when
    workspace = TempWorkspace("tracks_")

    # then
    assert Path(workspace.folder).parent == temp_root
    assert Path(workspace.folder).name.startswith("tracks_")


async def test_run_in_worker_returns_the_result_of_the_work(temp_root: Path) -> None:
    # given
    workspace = TempWorkspace("tracks_")

    # when
    result = await workspace.run_in_worker(lambda left, right: left + right, 2, 3)

    # then
    assert result == 5


def test_close_removes_the_folder_and_the_source_file(temp_root: Path) -> None:
    # given
    workspace = TempWorkspace("tracks_")
    workspace.source_file = _source_file(temp_root)
    (Path(workspace.folder) / "track.wav").write_bytes(b"wav")

    # when
    workspace.close()

    # then
    assert list(temp_root.iterdir()) == []


async def test_close_during_work_removes_what_the_worker_writes_after_it(temp_root: Path) -> None:
    # given
    workspace = TempWorkspace("tracks_")
    workspace.source_file = _source_file(temp_root)
    started = threading.Event()
    release = threading.Event()

    def careless_work() -> None:
        started.set()
        release.wait(5)
        folder = Path(workspace.folder)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "late.wav").write_bytes(b"late")

    running = asyncio.ensure_future(workspace.run_in_worker(careless_work))
    assert await asyncio.to_thread(started.wait, 5)

    # when
    workspace.close()
    left_while_running = _left_files(temp_root)
    release.set()
    await running

    # then
    assert left_while_running == []
    assert _left_files(temp_root) == []


async def test_work_that_starts_after_close_is_refused(temp_root: Path) -> None:
    # given
    workspace = TempWorkspace("tracks_")
    workspace.close()
    ran: list[bool] = []

    # when
    with pytest.raises(RuntimeError, match=r"^The temporary workspace is closed\.$"):
        await workspace.run_in_worker(ran.append, True)

    # then
    assert ran == []
    assert _left_files(temp_root) == []
