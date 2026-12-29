"""Writing a file whole or not at all, beside the one it replaces."""

from __future__ import annotations

import os
import secrets
import shutil
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from wrapkit.io import write_frame

if TYPE_CHECKING:
    import pandas as pd

__all__ = ["check_target", "write_file"]


def check_target(path: str | Path) -> Path:
    """Refuse a file that cannot be written, before anything is fetched for it.

    Args:
        path: The file to create or replace.

    Returns:
        The file itself, or the one it points to if it is a symbolic link. A
        device or a pipe is returned as given, unopened.

    Raises:
        OSError: If its folder does not exist, or if the file exists and is
            read-only or locked by another program.
    """
    path = Path(path)
    if _is_device(path):
        return path
    target = path.resolve() if path.is_symlink() else path
    if not target.parent.is_dir():
        msg = f"Cannot save file into a non-existent directory: '{target.parent}'"
        raise OSError(msg)
    if target.exists():
        with target.open("ab"):
            pass
    return target


def _is_device(path: Path) -> bool:
    """Say whether a path names a device or a pipe, such as ``/dev/stdout``.

    Args:
        path: The path.

    Returns:
        ``True`` for anything that exists and is neither a file nor a folder.
    """
    return path.exists() and not path.is_file() and not path.is_dir()


def _write_device(frame: pd.DataFrame, device: Path) -> None:
    """Send a frame, as CSV, to a device or a pipe.

    :func:`wrapkit.io.write_frame` replaces its target, which a device cannot
    be, so the CSV is made in a temporary folder and its bytes are sent on.

    Args:
        frame: The data.
        device: The device or pipe, such as ``/dev/stdout``.
    """
    with tempfile.TemporaryDirectory() as folder:
        draft = write_frame(frame, Path(folder) / "records.csv")
        data = draft.read_bytes()
    with device.open("wb") as stream:
        stream.write(data)


def write_file(frame: pd.DataFrame, path: str | Path) -> None:
    """Write a frame to a new file, then move it over ``path``.

    A write that fails (a full disk, a stopped program) leaves the earlier file
    as it was. The new file is written in a folder of its own beside the target.
    That folder is made here and not with :mod:`tempfile`, whose folders are
    private: on Windows a file moved out of one stays closed to other accounts.
    A device or a pipe is written directly: there is nothing to replace.

    Args:
        frame: The data.
        path: The file to create or replace; its extension names the format
            (see :func:`wrapkit.io.write_frame`).
    """
    target = check_target(path)
    if _is_device(target):
        _write_device(frame, target)
        return
    folder = target.with_name(f".eredes-{secrets.token_hex(8)}")
    folder.mkdir(mode=0o777 if os.name == "nt" else 0o700)
    try:
        # Under the caller's own name, which may differ from a link's target.
        draft = folder / Path(path).name
        write_frame(frame, draft)
        if target.exists():
            shutil.copymode(target, draft)
        draft.replace(target)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
