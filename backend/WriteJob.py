import json
import os
import uuid
from typing import List

from backend.Checksum import ChecksumType
from backend.Encryption import E_Mode
from backend.Fingerprint import Fingerprint
from backend.Folder import Folder
from backend.Job import EntryState, Job
from backend.Log import Log, LogEntry
from backend.TableOfContent import TableOfContent, TOC_Header, TOC_State
from backend.TapeDrive import TapeDrive

class WriteJob:

    """
    The complete run list of one write request, queued in one go:

        rewind -> first TOC -> per file, the largest first: checksum, encrypt and write (one pipe) -> last TOC -> rewind [-> eject]

    The order on the tape is the order of the queue (see Job). The first TOC does not wait for a checksum: it holds the plan and the
    keys (state IDLE, no checksum values), so the tape starts as soon as the first file is checksummed. The last TOC is
    made just before it is written (state COMPLETE, or FAILED if a step failed) and holds the checksums of all files. A tape cannot be
    changed in place, so the first TOC could never be completed afterwards. After a failure no further file is written, but the last
    TOC and the rewind still run. The eject only runs if the job succeeded and `eject=True`, it is off by default.

        >>> job = WriteJob("/data/in", td, "passphrase", "/path/to/storage")
        >>> job.queue()
        >>> job.wait()
        >>> print(job)

    | `WriteJob.`        | Description                                                          |
    |--------------------|----------------------------------------------------------------------|
    | `queue()`          | Checks the request, reads the leading TOC, queues everything, returns the ids |
    | `wait(timeout)`    | Blocks until everything is finished, False on timeout                |
    | `state`            | `NEW`, `RUNNING`, `COMPLETED` or `FAILED`                            |
    | `folder`, `toc`    | what is written; `folder.files[n].state` is the result per file      |
    | `messages`         | what did not go as asked although the tape may be good (no TOC copy) |

    `queue()` refuses the request up front if the folder is empty, the tape is missing or write
    protected, the files do not fit the native capacity of the tape or there is no leading TOC. There is no encrypted copy of a file: the
    encryption is part of the tape write (`openssl ... < file | dd of=/dev/nstX`), the disk holds the originals only.
    The two TOCs are the standard input of their `dd`, nothing is written to disk but their copies in the library `tocDir`
    (`TableOfContent.keep()`, no library if it is `""`). A TOC gets there when it is on the tape: after its step completed,
    exactly the bytes that were written. A copy that cannot be kept changes nothing for the tape or the job, it is in
    `messages` and an ERROR in the log.

    A tape is only written if its leading TOC was read cleanly: `queue()` reads it (`Fingerprint.of()`, the tape is rewound
    before and after). Otherwise it raises `ValueError` and nothing is written: the operator changes the tape or formats it.
    The TOCs get the fingerprint of the chip if it carries one, else that of the leading TOC. A write never makes one.

    Without a passphrase the request is refused ("Passphrase for encryption required"), unless
    `unencrypted=True`: then the TOC removes all encryption (see `TableOfContent.removeEncryption()`),
    nothing is encrypted and the TOC is not sealed. `unencrypted` and a passphrase exclude each
    other, `encryption` is ignored with `unencrypted`.
    """

    def __init__(self, inputDir: str, tapeDrive: TapeDrive, passphrase: str, tocDir: str = "",
                 checksum: ChecksumType = ChecksumType.SHA256, encryption: E_Mode = E_Mode.AES256CBC,
                 eject: bool = False, unencrypted: bool = False):
        if unencrypted and passphrase:
            raise ValueError("A passphrase and unencrypted exclude each other")
        if not unencrypted and not passphrase:
            raise ValueError("Passphrase for encryption required")
        if not unencrypted and encryption is E_Mode.NONE:
            raise ValueError("No encryption needs unencrypted=True")

        self.drive: TapeDrive = tapeDrive
        self.passphrase: str = passphrase
        self.tocDir: str = tocDir
        self.eject: bool = eject
        self.runlist: str = str(uuid.uuid4())
        self.entries: List[str] = []
        self.firstToc: str = ""         # entry id of the write of the first TOC
        self.lastToc: str = ""          # and of the last one
        self.messages: List[str] = []
        self._written: dict = {}        # "leading" / "trailing" -> the TOC as it goes to the tape

        self.folder: Folder = Folder(inputDir, checksum, encryption)
        self.toc: TableOfContent = TableOfContent(self.folder, TOC_Header(tapeDrive, Job.limit))
        self.toc.header.fingerprint = ""        # that of the tape, `queue()` asks for it
        if unencrypted:
            self.toc.removeEncryption()

    def _check(self) -> None:
        total: int = sum(f.size for f in self.folder.files)
        if not self.folder.files:
            raise ValueError("No files in " + self.folder.path)
        self.drive.requireTape()
        tape = self.drive.tape
        if tape.write_protect:
            raise ValueError("The tape is write protected")
        if tape.type.native_capacity and total > tape.type.native_capacity:
            raise ValueError("The files (" + str(total) + " bytes) do not fit the tape (" + str(tape.type.native_capacity) + " bytes)")

    def _firstToc(self) -> None:
        """Runs right before the first TOC is written: the plan and the keys, no checksum values (they are in the last TOC)."""
        self._written["leading"] = self.toc.seal(self.passphrase, checksums=False)
        Job.Get(self.firstToc).command.feed(self._written["leading"].encode())

    def _lastToc(self) -> None:
        """Runs right before the last TOC is written, when the results of all files are known."""
        if Job.Get(self.firstToc).state is not EntryState.COMPLETED:
            raise RuntimeError("The first TOC is not on the tape, the tape was not touched")
        self.toc.header.state = TOC_State.FAILED if Job.Failed(self.runlist) else TOC_State.COMPLETE
        self._written["trailing"] = self.toc.seal(self.passphrase)
        Job.Get(self.lastToc).command.feed(self._written["trailing"].encode())

    def _keep(self, kind: str) -> None:
        """Runs after a TOC went to the tape."""
        if not self.tocDir:
            return
        try:
            TableOfContent.keep(self.tocDir, self._written[kind], kind)
        except (OSError, ValueError) as ex:
            message: str = "The " + kind + " TOC is on the tape, but not in the library: " + str(ex)
            self.messages.append(message)
            Log.get("TOC").error(LogEntry("KEEP", kind + " TOC", state="FAILED", details=(message,)))

    def queue(self) -> List[str]:
        if self.entries:
            raise RuntimeError("This job is queued already")
        self._check()
        self.toc.header.fingerprint = Fingerprint.of(self.drive)

        with Job.lock:      # a job of the tape: it replaces the results of the last one, JobBusy while that one runs
            r: str = Job.NewList(self.toc.header.fingerprint, self.runlist)

            self.drive.Rewind(runlist=r)                    # the first TOC does not wait for any checksum: the tape starts with the first file
            self.firstToc = self.drive.Write(runlist=r, prepare=self._firstToc, blocksize=TapeDrive.TOC_BLOCK, affects="first TOC",
                                              then=lambda: self._keep("leading"))
            self.folder.queueWrite(self.drive, r)                   # file by file: checksum, then encrypt and write in one pipe
            self.lastToc = self.drive.Write(runlist=r, always=True, prepare=self._lastToc, blocksize=TapeDrive.TOC_BLOCK, affects="last TOC",
                                             then=lambda: self._keep("trailing"))
            self.drive.Rewind(runlist=r, always=True)
            if self.eject:
                self.drive.Eject(runlist=r)                 # only after success: a failed job aborts it

            self.entries = [e.id for e in Job.queue if e.runlist == r]
        return self.entries

    def wait(self, timeoutSec: float = 0) -> bool:
        return Job.Wait(self.entries, timeoutSec)

    @property
    def state(self) -> str:
        if not self.entries:
            return "NEW"
        states = [Job.Get(e).state for e in self.entries]
        if any(s not in Job.FINISHED for s in states):
            return "RUNNING"
        return "COMPLETED" if all(s is EntryState.COMPLETED for s in states) else "FAILED"

    def _asdict(self) -> dict:
        return {
            "runlist": self.runlist,
            "state": self.state,
            "fingerprint": self.toc.header.fingerprint,
            "drive": self.drive.id,
            "messages": self.messages,
            "files": [{"id": f.id, "path": f.path.relPath, "state": f.state.name} for f in self.folder.files],
        }

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)
