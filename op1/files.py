"""Keep files on the workstation. A device mount is only ever a backup source."""

import json
import os
import stat
import sys
from contextlib import contextmanager, suppress
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = Path("/System/Volumes/Data" if sys.platform == "darwin" else "/")


@contextmanager
def local_parent(path: Path):
    parent = path.absolute().parent
    for location in (parent, parent.resolve()):
        if any(location.is_relative_to(root) for root in ("/Volumes", "/mnt", "/media", "/dev")):
            raise ValueError("Use local copies on the startup disk, outside mounted volumes")
    directory = os.open(parent.resolve(strict=True), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if os.fstat(directory).st_dev != DATA.stat().st_dev:
            raise ValueError("Use local copies on the startup disk")
        yield directory
    finally:
        os.close(directory)


@contextmanager
def local(path: Path, writing=False):
    """Open a regular file via a pinned parent, creating outputs exclusively."""
    with local_parent(path) as directory:
        if not writing:
            info = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_dev != DATA.stat().st_dev:
                raise ValueError("Expected a regular local file")
        flags = os.O_RDWR | os.O_CREAT | os.O_EXCL if writing else os.O_RDONLY
        fd = os.open(path.name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
        info = os.fstat(fd)
        try:
            with os.fdopen(fd, "w+b" if writing else "rb") as file:
                if not stat.S_ISREG(info.st_mode) or info.st_dev != DATA.stat().st_dev:
                    raise ValueError("Expected a regular local file")
                yield file
        except BaseException:
            if writing:
                with suppress(OSError):
                    if os.path.samestat(
                        info, os.stat(path.name, dir_fd=directory, follow_symlinks=False)
                    ):
                        os.unlink(path.name, dir_fd=directory)
            raise


def new_directory(path: Path):
    with local_parent(path) as parent:
        os.mkdir(path.name, 0o700, dir_fd=parent)


def read_json(path: Path):
    with local(path) as file:
        if os.fstat(file.fileno()).st_size > 4 * 1024 * 1024:
            raise ValueError("Score or edit specification exceeds 4 MiB")
        return json.load(file)


def write_json(path: Path, obj):
    data = json.dumps(obj, indent=2, allow_nan=False) + "\n"
    with local(path, writing=True) as file:
        file.write(data.encode("utf-8"))
