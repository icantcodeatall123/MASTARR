"""Disk access used by the library: folders, free space, and moving files into place.

Ported (reduced) from Radarr src/NzbDrone.Common/Disk/{DiskProviderBase,DiskTransferService}.cs. Transfers follow
DiskTransferService.TransferFile: hardlink when asked and possible, otherwise copy (verifying the size), or move; folders
follow TransferFolder.
TODO(ref): Radarr's transfer verification modes, retries and the Windows/mono specific paths are reduced to a size check.
"""

from __future__ import annotations

import logging
import os
import shutil
import stat
import time
from enum import Enum

log = logging.getLogger(__name__)


class TransferMode(Enum):
    MOVE = "move"
    COPY = "copy"
    HARDLINK = "hardlink"
    HARDLINK_OR_COPY = "hardlinkOrCopy"


class DiskTransferError(OSError):
    pass


def folder_exists(path: str) -> bool:
    return os.path.isdir(path)


def file_exists(path: str) -> bool:
    return os.path.isfile(path)


def get_directories(path: str) -> list[str]:
    try:
        return sorted(e.path for e in os.scandir(path) if e.is_dir(follow_symlinks=True))
    except OSError:
        return []


def get_files(path: str, recursive: bool) -> list[str]:
    if not os.path.isdir(path):
        return []
    if not recursive:
        return sorted(e.path for e in os.scandir(path) if e.is_file())
    out: list[str] = []
    for root, _dirs, files in os.walk(path):
        out.extend(os.path.join(root, f) for f in files)
    return sorted(out)


def get_file_size(path: str) -> int:
    return os.path.getsize(path)


def file_size_if_exists(path: str) -> int | None:
    """The file's size, or None when there's no file there: one stat instead of FileExists + GetFileSize, which adds
    up over a network share."""
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_size if stat.S_ISREG(info.st_mode) else None


def drop_cache(path: str) -> None:
    """Let Linux drop a file's pages from its page cache (Mastarr's addition). Reading a library file once (its media
    info, an archive being unpacked) otherwise leaves it cached, and across a library that's gigabytes held by Docker's
    VM. A no-op where posix_fadvise doesn't exist (Windows) or the file can't be opened."""
    advise = getattr(os, "posix_fadvise", None)
    if advise is None:
        return
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        advise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    except OSError:
        pass
    finally:
        os.close(fd)


def get_available_space(path: str) -> int | None:
    """GetAvailableSpace: free bytes on the volume holding the path (or its nearest existing parent)."""
    probe = path
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            return None
        probe = parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return None


def get_space(path: str) -> tuple[int, int] | None:
    """Free and total bytes on the volume holding an existing path, from one call (each is a round trip on a network
    share)."""
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return usage.free, usage.total


def get_total_size(path: str) -> int | None:
    try:
        return shutil.disk_usage(path).total
    except OSError:
        return None


def folder_writable(path: str) -> bool:
    """FolderWritable: write and delete a test file."""
    test = os.path.join(path, ".mastarr_write_test")
    try:
        with open(test, "w", encoding="utf-8") as f:
            f.write("x")
        os.remove(test)
        return True
    except OSError:
        return False


def create_folder(path: str) -> None:
    os.makedirs(path, exist_ok=True)


def delete_file(path: str) -> None:
    os.remove(path)


def delete_folder(path: str, recursive: bool) -> None:
    if recursive:
        shutil.rmtree(path)
    else:
        os.rmdir(path)


def is_folder_empty(path: str) -> bool:
    """No files anywhere below it (empty sub folders don't count), like Radarr's DeleteEmptyFolders check."""
    return not get_files(path, True)


ROLLBACK_WAIT = 3.0  # WaitForIO: "give the IO stack a bit of time to recover, ... if remote NAS devices are involved"


def _rollback_copy(source: str, target: str) -> None:
    """RollbackCopy: a copy that failed partway (a NAS dropping the connection) leaves no partial file behind, which
    would otherwise make every later import of it fail with "Destination already exists"."""
    log.debug("Rolling back file copy [%s] to [%s].", source, target)
    try:
        time.sleep(ROLLBACK_WAIT)
        if os.path.exists(target):
            os.remove(target)
    except OSError:
        log.exception("Failed to properly rollback the file copy [%s] to [%s], file may be left in target path.", source, target)


def copy_file(source: str, target: str) -> None:
    """shutil.copyfile, asking the filesystem to do the copy first (copy_file_range, Mastarr's addition). On a NAS share
    the NAS copies the file itself (SMB server-side copy), so a movie never crosses the network twice or passes
    through Docker's memory; on a local disk the kernel copies it without Python reading it. Falls back to a plain copy
    where that isn't possible (another drive, Windows)."""
    copy_range = getattr(os, "copy_file_range", None)
    if copy_range is not None:
        with open(source, "rb") as src, open(target, "wb") as dst:
            size = os.fstat(src.fileno()).st_size
            done = 0
            while done < size:
                try:
                    n = copy_range(src.fileno(), dst.fileno(), size - done)
                except OSError:
                    if done:
                        raise
                    break  # not supported here: copy it the usual way
                if n == 0:
                    break
                done += n
        if done == size:
            return
    shutil.copyfile(source, target)


def transfer_file(source: str, target: str, mode: TransferMode, overwrite: bool = False) -> TransferMode:
    """DiskTransferService.TransferFile. Returns the mode actually used."""
    if os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(target)):
        raise DiskTransferError(f"Source and destination can't be the same {source}")
    if os.path.exists(target):
        if not overwrite:
            raise DiskTransferError(f"Destination already exists. {target}")
        os.remove(target)
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    if mode in (TransferMode.HARDLINK, TransferMode.HARDLINK_OR_COPY):
        try:
            os.link(source, target)
            return TransferMode.HARDLINK
        except OSError as e:
            if mode == TransferMode.HARDLINK:
                raise DiskTransferError(f"Hardlinking failed: {e}") from e
            log.debug("Hardlink '%s' to '%s' failed (%s), copying instead.", source, target, e)
        mode = TransferMode.COPY
    if mode == TransferMode.COPY:
        try:  # TryCopyFileVerified
            copy_file(source, target)
            if os.path.getsize(source) != os.path.getsize(target):
                raise DiskTransferError(f"Failed to completely transfer [{source}] to [{target}], aborting.")
        except BaseException:
            _rollback_copy(source, target)
            raise
        # a copied video would otherwise sit in the page cache twice over (source and copy), gigabytes each
        drop_cache(source)
        drop_cache(target)
        return TransferMode.COPY
    shutil.move(source, target, copy_function=_copy_with_stat)
    drop_cache(target)  # a move across drives is a copy underneath
    return TransferMode.MOVE


def _copy_with_stat(source: str, target: str) -> None:
    """shutil.copy2 for a move across drives, through copy_file."""
    copy_file(source, target)
    shutil.copystat(source, target)


def _ignored(name: str, is_folder: bool) -> bool:
    """DiskTransferService.ShouldIgnore."""
    return name.startswith(".nfs") or (not is_folder and (name == "debug.log" or name.endswith(".socket")))


def _mount(path: str) -> int | None:
    """The volume holding the path or its nearest existing parent (Radarr compares GetMount(...).RootDirectory)."""
    probe = path
    while not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            return None
        probe = parent
    try:
        return os.stat(probe).st_dev
    except OSError:
        return None


def transfer_folder(source: str, target: str, mode: TransferMode) -> None:
    """DiskTransferService.TransferFolder: a rename on the same volume, otherwise file by file into the target (merging
    with what is there) and, for a move, the source folder deleted afterwards.

    TODO(ref): ResolveRealParentPath (symlinked parents) and the combined TransferMode result are skipped.
    """
    log.debug("%s Directory [%s] > [%s]", mode.value, source, target)
    if source == target:
        raise DiskTransferError(f"Source and destination can't be the same {source}")
    if mode == TransferMode.MOVE and source.casefold() == target.casefold() and folder_exists(target):
        # Move the folder out of the way to allow case-insensitive renames
        temp = source + ".backup~"
        os.rename(source, temp)
        if not folder_exists(target):
            log.debug("Rename Directory [%s] > [%s]", source, target)
            os.rename(temp, target)
            return
        # There were two separate folders, revert the intermediate rename and let the recursion deal with it
        os.rename(temp, source)
    if mode == TransferMode.MOVE and not folder_exists(target):
        source_mount = _mount(source)
        if source_mount is not None and source_mount == _mount(target):
            log.debug("Rename Directory [%s] > [%s]", source, target)
            os.rename(source, target)
            return
    if not folder_exists(target):
        create_folder(target)
        shutil.copymode(source, target)
    with os.scandir(source) as entries:
        items = sorted(entries, key=lambda e: e.name)
    for entry in items:
        if entry.is_dir() and not _ignored(entry.name, True):
            transfer_folder(entry.path, os.path.join(target, entry.name), mode)
    for entry in items:
        if entry.is_file() and not _ignored(entry.name, False):
            transfer_file(entry.path, os.path.join(target, entry.name), mode, overwrite=True)
    if mode == TransferMode.MOVE:
        left = sum(os.path.getsize(f) for f in get_files(source, False))
        if left > 100 * 1024 * 1024:
            raise DiskTransferError(f"Large files still exist in {source} after folder move, not deleting source folder")
        delete_folder(source, True)
