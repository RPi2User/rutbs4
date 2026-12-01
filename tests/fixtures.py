"""Test fixtures, made at run time in a temporary directory that is removed after the test class."""
import hashlib
import os
import random
import shutil
import tempfile
import unittest
from typing import List, Tuple

from backend.Checksum import ChecksumType
from backend.Command import Command
from backend.Encryption import E_Mode
from backend.Folder import Folder
from backend.TableOfContent import TableOfContent, TOC_Header, TOC_State
from backend.Tape import Tape
from backend.TapeDrive import TapeDrive


def tempdir(cls: type[unittest.TestCase]) -> str:
    "A new directory, removed when the class is done"
    path: str = tempfile.mkdtemp(prefix="tbkd-ut-")
    cls.addClassCleanup(shutil.rmtree, path, True)
    return path


def raw(path: str, size: int, seed: int = 1) -> str:
    "A file of `size` bytes, always the same for the same seed"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(random.Random(seed).randbytes(size))
    return path


def digest(path: str, algorithm: str) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, algorithm).hexdigest()


def blankToc(drive: TapeDrive, fingerprint: str = "ut-tape") -> str:
    "what a formatted tape begins with"
    header: TOC_Header = TOC_Header(drive, 1, fingerprint)
    header.state = TOC_State.BLANK
    with tempfile.TemporaryDirectory() as empty:
        toc: TableOfContent = TableOfContent(Folder(empty, ChecksumType.NONE, E_Mode.NONE), header)
    toc.removeEncryption()
    return toc.seal()


class FakeTapeDrive(TapeDrive):

    """
    A drive that asks nobody: the device is a regular file (it has to exist, and every `Write()` truncates it, so one tape
    file fits), rewind and eject are the commands `rewindCommand` / `ejectCommand` if they are set, the tape is the one
    that `tapeOverride()` gives. Without them the steps are the real ones (the ioctls), only queued, never run.
    """

    def __init__(self, path: str, generic_path: str = "", blocksize: str = "128K", paths: List[Tuple[str, str]] | None = None,
                 wwid: str = "", tape: Tape | None = None, reserve: bool = False) -> None:
        super().__init__(path, generic_path, blocksize, paths, wwid, reserve)
        self.rewindCommand: Command | None = None
        self.ejectCommand: Command | None = None
        if tape is not None:
            self.tapeOverride(tape)

    @staticmethod
    def sysfsRead(path: str, attribute: str, root: str = "") -> str:
        return ""       # the host the tests run on may have a drive of the same name

    def refreshDrive(self) -> None:
        pass

    def refreshTape(self, reread: bool = True) -> None:
        pass

    def poll(self) -> None:
        self.refresh()

    def _reservation(self, operation) -> bool:
        return True

    def _ioctl(self, operation: str) -> Command:
        template: Command | None = {"rewind": self.rewindCommand, "eject": self.ejectCommand}.get(operation)
        if template is None:
            return super()._ioctl(operation)
        return Command(template.cmd, template.filesize, template.raw, dict(template.env))     # a step needs its own Command
