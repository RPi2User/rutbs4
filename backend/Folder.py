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
    Every file below one directory, largest first (the tape order), ids from 1. All or nothing: what cannot be read or
    is no regular file refuses the Folder. See docs/backend/Folder.md.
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
        """Queues Validate -> Write of every File (no start); returns the ids of the writes."""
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