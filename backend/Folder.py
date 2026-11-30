import json
import os
from typing import List

from backend.Encryption import E_Mode, Encryption, Key
from backend.File import File
from backend.Command import Command
from backend.Job import Job
from backend.Checksum import ChecksumType
from backend.TapeDrive import TapeDrive

class Folder:

    """
    All files below one directory, sub directories included, sharing one checksum type and
    one encryption mode. The files are sorted by size, the largest first, equal sizes by relative path; that order is the tape
    order, and `File.id` is the tape file number (tape file 0 is the TOC, so ids start at 1). The order is fixed when the
    Folder is made and does not depend on timing. Why the largest first: it keeps the tape busy for the longest time, while
    checksum and encryption prepare the smaller ones, which take less time each, so the drive does not run dry.
    The checksum defaults to SHA256 (pass `ChecksumType.NONE` to switch it off).
    **What is below the directory is all in the list, or there is no list** (`SystemError`): if anything cannot be read, or is
    neither a regular file nor a directory (a symlink, a pipe, a socket, a device), it would be missing on the tape. A name that
    is no line of UTF-8 text raises `FileNotFoundError`. Directories without a file are not in the list.
    """

    SCAN_DEADLINE_MS: int = 60000   # a big tree on a slow disk; not a system command in the 2 s sense

    def __init__(self, path: str, checksumType: ChecksumType = ChecksumType.SHA256, encryptionMode: E_Mode = E_Mode.NONE):
        self.files: List[File] = []
        self.path: str = path
        self._checksumType: ChecksumType = checksumType
        self._encMode: E_Mode = encryptionMode

        left: Command = self._find(path, "! -type f ! -type d")      # symlinks, pipes, ...: asked first, they refuse the Folder
        if left.stdout:
            more: str = " and " + str(len(left.stdout) - 5) + " more" if len(left.stdout) > 5 else ""
            raise SystemError("[ERROR] Not everything below " + path + " can be written to tape, only regular files: " +
                              ", ".join(left.stdout[:5]) + more)
        find_files: Command = self._find(path, "-type f")

        # find does not promise any order, the tape order must not depend on it: the largest first, then by path
        files: List[File] = [File(0, filepath, self.path) for filepath in find_files.stdout]     # every File brings its own Key and IV
        files.sort(key=lambda f: (-f.size, f.path.relPath))
        for _id, file in enumerate(files, start=1):
            file.id = _id
            file.cksum.setType(self._checksumType)
            file.encryption_scheme.mode = self._encMode
            self.files.append(file)

    def _find(self, path: str, which: str) -> Command:
        command: Command = Command("find " + Command.quote(path) + " " + which)
        Job.Run(command, deadlineMs=self.SCAN_DEADLINE_MS)
        # an incomplete list would write an incomplete tape: killed, or something could not be read (exit code 1)
        if command.killed or command.exitCode != 0:
            raise SystemError("[ERROR] Scanning " + path + " failed: " + " ".join(command.status_msg + command.stderr))
        return command

    # Both are decided with the request and cannot be changed afterwards: assigning raises AttributeError.
    # To change them, create a new Folder. The one exception is removeEncryption(), see TableOfContent.
    @property
    def checksumType(self) -> ChecksumType:
        return self._checksumType

    @property
    def encMode(self) -> E_Mode:
        return self._encMode

    def removeEncryption(self) -> None:
        """Every File becomes a plain one: mode NONE and no key. Only before anything is queued."""
        self._encMode = E_Mode.NONE
        for file in self.files:
            file.encryption_scheme = Encryption(Key(empty=True), E_Mode.NONE)

    def queueWrite(self, tapeDrive: TapeDrive, runlist: str = "") -> List[str]:
        """
        Queues the phases Validate -> Write of every File in this Folder (see File), the encryption is part of the write.
        File by file, so the first File is on its way to the tape while the checksums of the others still run: a checksum
        reads a file completely before the tape needs it, and it puts the source under full load while the tape is still waiting.
        Nothing is started here, Job.Work()/Job.Refresh() drives the actual execution.

        All Entries get the given runlist id: if one File fails, the Files after it are
        not written anymore (see Job).

        Returns the id of the tape write of every File, so the caller can wait for them to reach EntryState.COMPLETED/FAILED.
        """
        done: List[str] = []

        for file in self.files:
            entry: str = file.Validate(runlist=runlist, drive=tapeDrive.id)
            done.append(file.Write(tapeDrive, runlist=runlist, dependsOn=entry))

        return done

    # SYSTEM
    def __str__(self) -> str:
        return json.dumps(self._asdict(),indent=2)
    
    def _asdict(self) -> dict:
        data = {
            "path": self.path,
            "encryption_type": self.encMode.name,
            "files" : [file._asdict() for file in self.files]
        }
        return data