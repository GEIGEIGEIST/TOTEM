"""Find the XIAO nRF52840 UF2 bootloader drive and copy firmware onto it.

Success is only reported when every byte was handed to the drive AND the drive
then disappeared, which is what the bootloader does after it has received the
last block. Anything else is reported as a failure.
"""
from __future__ import annotations

import errno
import hashlib
import os
import stat
import struct
import sys
import time
from pathlib import Path

UF2_MAGIC_START0 = 0x0A324655
UF2_MAGIC_START1 = 0x9E5D5157
UF2_MAGIC_END = 0x0AB16F30
UF2_FLAG_NOT_MAIN_FLASH = 0x00000001
UF2_FLAG_FAMILY_ID = 0x00002000
NRF52840_FAMILY = 0xADA52840
# Application area of an nRF52840 with the Adafruit bootloader. Below is the
# MBR/SoftDevice, above is the bootloader itself; neither may be written.
APP_START = 0x26000
APP_END = 0xF4000

CHUNK = 4096
BLOCK = 512
INFO_NAME = "INFO_UF2.TXT"
PERMISSION_HELP = ("On macOS, allow your terminal under System Settings > Privacy & Security > "
                   "Files and Folders > Removable Volumes.")


class FlashError(Exception):
    """wrote is True if firmware bytes reached the drive, so the half's contents are unknown."""

    def __init__(self, message: str, wrote: bool = False):
        super().__init__(message)
        self.wrote = wrote


def check_uf2(data: bytes) -> None:
    """Raise FlashError unless data is a complete nRF52840 application UF2."""
    if not data or len(data) % 512:
        raise FlashError("Not a UF2 file: size is not a multiple of 512 bytes.")
    total = len(data) // 512
    for index in range(total):
        block = data[index * 512:(index + 1) * 512]
        magic0, magic1, flags, address, size, number, count, family = struct.unpack_from("<8I", block)
        end = struct.unpack_from("<I", block, 508)[0]
        if (magic0, magic1, end) != (UF2_MAGIC_START0, UF2_MAGIC_START1, UF2_MAGIC_END):
            raise FlashError(f"Not a UF2 file: bad magic number in block {index}.")
        if not flags & UF2_FLAG_FAMILY_ID or family != NRF52840_FAMILY:
            raise FlashError("This UF2 file is not built for the nRF52840.")
        if flags & UF2_FLAG_NOT_MAIN_FLASH:
            raise FlashError(f"UF2 block {index} is not application data.")
        if number != index or count != total:
            raise FlashError("The UF2 file is incomplete or its blocks are out of order.")
        if not 0 < size <= 476:
            raise FlashError(f"UF2 block {index} has an invalid payload size.")
        if address < APP_START or address + size > APP_END:
            raise FlashError(f"UF2 block {index} writes outside the application area.")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def default_roots() -> list[tuple[Path, int]]:
    """(directory, depth) pairs to search for mounted drives.

    TOTEM_VOLUME_ROOTS (separated like PATH) overrides the platform default.
    """
    override = os.environ.get("TOTEM_VOLUME_ROOTS")
    if override:
        return [(Path(p), 2) for p in override.split(os.pathsep) if p]
    if sys.platform == "darwin":
        return [(Path("/Volumes"), 1)]
    return [(Path("/media"), 2), (Path("/run/media"), 2)]


def _read_info(volume: Path) -> dict[str, str] | None:
    """The drive's INFO_UF2.TXT, or None. PermissionError is passed to the caller."""
    path = volume / INFO_NAME
    try:
        # lstat rather than Path.is_file(), which can hide permission errors.
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        with open(path, "rb") as handle:
            text = handle.read(4096).decode("utf-8", "replace")
    except PermissionError:
        raise
    except OSError:
        return None
    info = {}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            info[key.strip().lower()] = value.strip()
    return info


def _mentions(info: dict[str, str], word: str) -> bool:
    return any(word in info.get(key, "").lower() for key in ("model", "board-id"))


def _model(info: dict[str, str]) -> str:
    return info.get("model") or info.get("board-id") or "Unknown board"


def _subdirs(path: Path) -> list[Path]:
    try:
        # Symlinks are skipped: /Volumes/Macintosh HD points at /.
        return sorted(p for p in path.iterdir() if p.is_dir() and not p.is_symlink())
    except OSError:
        return []


def _volume_present(volume: Path) -> bool:
    try:
        os.stat(volume / INFO_NAME)
        return True
    except OSError:
        return False


class Flasher:
    def __init__(self, roots: list[tuple[Path, int]] | None = None,
                 reboot_timeout: float = 15.0, poll: float = 0.25, present=_volume_present):
        self.roots = default_roots() if roots is None else roots
        self.reboot_timeout = reboot_timeout
        self.poll = poll
        self.present = present

    def scan(self) -> tuple[list, list, list]:
        """(XIAO nRF52840 drives, other nRF52840 drives, volumes we may not read)."""
        found, others, denied = [], [], []
        for root, depth in self.roots:
            level = _subdirs(root)
            for step in range(depth):
                deeper = []
                for volume in level:
                    try:
                        info = _read_info(volume)
                    except PermissionError:
                        denied.append(volume)
                        continue
                    if info is None:
                        if step + 1 < depth:
                            deeper.extend(_subdirs(volume))
                    elif _mentions(info, "nrf52840"):
                        (found if _mentions(info, "xiao") else others).append((volume, info))
                level = deeper
        return found, others, denied

    def find(self) -> list[tuple[Path, dict[str, str]]]:
        return self.scan()[0]

    def device(self) -> dict:
        return self._describe(*self.scan())

    @staticmethod
    def _describe(found: list, others: list, denied: list) -> dict:
        if len(found) == 1:
            volume, info = found[0]
            return {"connected": True, "volume": str(volume),
                    "detail": f"{_model(info)} is in bootloader mode."}
        if found:
            names = ", ".join(f"{_model(i)} at {v}" for v, i in found)
            detail = f"{len(found)} bootloader drives are mounted ({names}). Leave only one half connected."
        elif denied:
            names = ", ".join(str(v) for v in denied)
            detail = f"Not allowed to read {names}, so the bootloader drive cannot be checked. {PERMISSION_HELP}"
        elif others:
            names = ", ".join(f"{_model(i)} at {v}" for v, i in others)
            detail = f"Found {names}: an nRF52840 bootloader, but not a XIAO, so it will not be flashed."
        else:
            detail = "No bootloader drive. Connect one half by USB and double-tap its reset button."
        return {"connected": False, "volume": None, "detail": detail}

    def flash(self, data: bytes, filename: str = "firmware.uf2") -> Path:
        """Write a validated UF2 image to the single bootloader drive."""
        check_uf2(data)
        found, others, denied = self.scan()
        if len(found) != 1:
            raise FlashError(self._describe(found, others, denied)["detail"])
        volume = found[0][0]
        target = volume / filename
        total = len(data)
        # The last UF2 block goes out alone: the bootloader cannot restart before
        # it has that one, so an earlier error can never be mistaken for success.
        last = total - BLOCK
        chunks = [data[i:min(i + CHUNK, last)] for i in range(0, last, CHUNK)] + [data[last:]]
        confirmed = 0
        progress = [0]  # bytes accepted by write(), confirmed or not
        fd = None
        failure: OSError | None = None
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(target, flags, 0o644)
            # Syncing every chunk tells us how much really reached the drive.
            for chunk in chunks:
                self._write_chunk(fd, chunk, progress)
                confirmed += len(chunk)
        except OSError as exc:
            failure = exc
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError as exc:
                    failure = failure or exc
        wrote = progress[0] > 0

        if failure is not None:
            # The drive may vanish while the final block is being confirmed.
            if confirmed < last or fd is None or failure.errno in (errno.ENOSPC, errno.EROFS,
                                                                  errno.EACCES, errno.EPERM):
                raise FlashError(self._explain(failure, confirmed, total), wrote)

        deadline = time.monotonic() + self.reboot_timeout
        while self.present(volume):
            if time.monotonic() >= deadline:
                if failure is not None:
                    raise FlashError(self._explain(failure, confirmed, total), wrote)
                raise FlashError(
                    "The file was copied but the drive did not restart, so the bootloader did not "
                    "accept it. Double-tap reset and try again.", wrote=True)
            time.sleep(self.poll)
        return volume

    @staticmethod
    def _write_chunk(fd: int, chunk: bytes, progress: list) -> None:
        view = memoryview(chunk)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError(errno.EIO, "short write")
            progress[0] += written
            view = view[written:]
        os.fsync(fd)

    @staticmethod
    def _explain(exc: OSError, confirmed: int, total: int) -> str:
        if exc.errno in (errno.EACCES, errno.EPERM):
            return f"Not allowed to write to the bootloader drive. {PERMISSION_HELP}"
        return (f"Flashing failed after {confirmed} of {total} bytes: {exc.strerror or exc}. "
                "The half may be left without working firmware; double-tap reset and flash again.")
