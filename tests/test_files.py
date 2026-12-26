"""Tests of how files are written: whole or not at all."""

from __future__ import annotations

import os
import stat
import subprocess  # ruff: ignore[suspicious-subprocess-import] - runs icacls, a fixed system program
from pathlib import Path

import pandas as pd
import pytest
import responses

from eredes.files import write_file
from tests.conftest import MUNICIPAL, NATIONAL, municipal_rows, national_rows, serve


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """Return an empty folder (``tmp_path`` holds the test's home folder)."""
    path = tmp_path / "files"
    path.mkdir()
    return path


@pytest.mark.parametrize(
    ("name", "text"),
    # Text that the writer of each format refuses when it comes to it.
    [
        ("out.csv", "\ud800"),
        ("out.parquet", "\ud800"),
        ("out.json", "\ud800"),
        ("out.xlsx", "\x01"),
    ],
)
def test_failed_write_keeps_the_file(folder, name, text):
    """A write that stops halfway leaves the earlier file, and nothing beside it."""
    path = folder / name
    write_file(pd.DataFrame({"a": ["earlier"] * 3000}), path)
    before = path.read_bytes()
    broken = pd.DataFrame({"a": pd.Series(["later"] * 3000 + [text], dtype=object)})
    with pytest.raises(Exception, match=r"surrogates|cannot be used"):
        write_file(broken, path)
    assert path.read_bytes() == before
    assert list(folder.iterdir()) == [path]


@responses.activate
def test_failed_update_keeps_the_file(client, folder, monkeypatch):
    """A full disk during update_csv leaves the stored records as they were."""
    path = folder / "file.csv"
    serve(MUNICIPAL, municipal_rows())
    client.update_csv(path, MUNICIPAL)
    before = path.read_bytes()

    def full(frame, target, **options):
        Path(target).write_text("data,concelho\n2026-01", "utf-8")
        msg = "No space left on device"
        raise OSError(msg)

    monkeypatch.setattr(pd.DataFrame, "to_csv", full)
    with pytest.raises(OSError, match="No space left"):
        client.update_csv(path, MUNICIPAL)
    assert path.read_bytes() == before
    assert list(folder.iterdir()) == [path]


def _icacls(path: Path, *arguments: str) -> list[str]:
    """Run ``icacls`` on a file or folder; list who may do what with it."""
    # Run beside the file, so that the output starts with the bare name.
    shown = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - a fixed system program
        [
            Path(os.environ["SYSTEMROOT"], "System32", "icacls.exe"),
            path.name,
            *arguments,
        ],
        cwd=path.parent,
        capture_output=True,
        check=True,
    )
    listed = shown.stdout.decode(errors="replace").removeprefix(path.name)
    return [line.strip() for line in listed.splitlines() if ":(" in line]


@pytest.mark.skipif(os.name != "nt", reason="Windows access rights")
def test_written_file_has_the_rights_of_its_folder(folder):
    """Whoever may read the folder may read a file, new or replaced."""
    # pytest's folders are private: let the group Users read what is in this one.
    _icacls(folder, "/grant", "*S-1-5-32-545:(OI)(CI)R")
    direct, path = folder / "direct.csv", folder / "out.csv"
    direct.write_bytes(b"x")
    rights = _icacls(direct)
    assert len(rights) > 1
    for _ in range(2):
        write_file(pd.DataFrame({"a": [1]}), path)
        assert _icacls(path) == rights


@pytest.mark.skipif(os.name == "nt", reason="Windows has no file modes")
def test_replaced_file_keeps_its_mode(folder):
    """A file that others may write stays so."""
    path = folder / "out.csv"
    write_file(pd.DataFrame({"a": [1]}), path)
    path.chmod(0o664)
    write_file(pd.DataFrame({"a": [2]}), path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o664


def test_link_goes_on_pointing(folder):
    """Of a symbolic link, the file it points to is replaced, not the link."""
    store = folder / "store"
    store.mkdir()
    link = folder / "out.csv"
    try:
        link.symlink_to(store / "stored")
    except OSError:
        pytest.skip("symbolic links may not be made here")
    for value in (1, 2):
        write_file(pd.DataFrame({"a": [value]}), link)
        assert link.is_symlink()
        assert (store / "stored").read_text("utf-8").split() == ["a", str(value)]
    assert list(store.iterdir()) == [store / "stored"]


@pytest.mark.skipif(
    os.name != "nt" and getattr(os, "geteuid", int)() == 0, reason="root may write"
)
@pytest.mark.parametrize("method", ["to_file", "update_csv"])
@responses.activate
def test_read_only_file_is_refused_before_a_request(client, folder, method):
    """A file that may not be written is named in the error; nothing is fetched."""
    path = folder / "out.csv"
    path.write_text("datahora\n", "utf-8")
    path.chmod(stat.S_IREAD)
    with pytest.raises(PermissionError, match=r"out\.csv"):
        getattr(client, method)(path, NATIONAL)
    assert path.read_text("utf-8") == "datahora\n"
    path.chmod(stat.S_IREAD | stat.S_IWRITE)
    assert list(folder.iterdir()) == [path]
    assert len(responses.calls) == 0


@pytest.mark.parametrize("method", ["to_file", "update_csv"])
@responses.activate
def test_device_is_written_directly(client, folder, monkeypatch, method):
    """A device, such as /dev/stdout, takes the records and is not replaced."""
    monkeypatch.chdir(folder)
    serve(NATIONAL, national_rows(3))
    assert getattr(client, method)(os.devnull, NATIONAL) == 3
    assert not Path(os.devnull).is_file()
    assert not list(folder.iterdir())


@pytest.mark.parametrize("method", ["to_file", "update_csv"])
@responses.activate
def test_missing_folder_is_refused_before_a_request(client, tmp_path, method):
    """A folder that does not exist is an error, before anything is fetched."""
    with pytest.raises(OSError, match="non-existent directory"):
        getattr(client, method)(tmp_path / "none" / "out.csv", NATIONAL)
    assert len(responses.calls) == 0


@responses.activate
def test_folder_that_takes_no_new_entries(client, folder, monkeypatch):
    """Where no folder may be made, the error comes at once and the file stays."""
    path = folder / "out.csv"
    path.write_bytes(b"an earlier extract")
    serve(NATIONAL, national_rows(3))
    mkdir, tried = Path.mkdir, []

    def refused(new, *args, **options):
        # The request counter keeps its files elsewhere and may make its folder.
        if new.parent != folder:
            return mkdir(new, *args, **options)
        tried.append(new.name)
        msg = "Access is denied"
        raise PermissionError(13, msg, str(new))

    monkeypatch.setattr(Path, "mkdir", refused)
    with pytest.raises(PermissionError, match="Access is denied"):
        client.to_file(path, NATIONAL)
    assert [name[:8] for name in tried] == [".eredes-"]
    assert path.read_bytes() == b"an earlier extract"
    assert list(folder.iterdir()) == [path]
