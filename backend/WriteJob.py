import json
import os
import uuid
from typing import List

from backend.Checksum import ChecksumType
from backend.Command import Command
from backend.Encryption import E_Mode
from backend.Fingerprint import Fingerprint
from backend.Folder import Folder
from backend.Job import Entry, EntryState, Job, JobStop
from backend.Log import Log, LogEntry
from backend.ReadJob import ReadJob
from backend.TableOfContent import TableOfContent, TOC_Header, TOC_State
from backend.TapeDrive import TapeDrive

class WriteJob:

    """
    One write request, queued in one go:
        rewind -> leading TOC -> per file, largest first: checksum, encrypt + write -> trailing TOC -> rewind [-> eject]
    `queue()` refuses up front (ValueError) and needs a tape with a readable leading TOC. See docs/backend/WriteJob.md.
    """

    ENDED: dict = {"CANCELLED": "Cancelled on request: a CANCELLED TOC at the begin of the tape hides what was written",
                   "UNTOUCHED": "Cancelled on request before the tape was written: it is as it was",
                   "ABORTED": "Aborted on request: the tape is not valid, write it again or format it"}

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
        self._steps: List[Entry] = []   # those of `entries`, kept: the registry may forget them
        self.firstToc: str = ""         # entry id of the write of the first TOC
        self.lastToc: str = ""          # and of the last one
        self.messages: List[str] = []
        self._written: dict = {}        # "leading" / "trailing" / "cancelled" -> the TOC as it goes to the tape
        self.ended: str = ""            # CANCELLED or ABORTED, once a request has ended the job
        self._swapped: bool = False     # the leading TOC on the tape was another one than the look read: REFUSED
        self._hide: List[Entry] = []    # rewind, CANCELLED TOC, rewind: what a cancel queued once the tape was written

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

    def _sameTape(self, read: str, seen: dict) -> None:
        "Runs before anything is written: the leading TOC on the tape is still the one the look read, else the job ends"
        other: str = ReadJob.otherTape(read, seen)
        if other:
            self._swapped = True
            self.drive.recheck()
            self.messages.append(other + ": nothing was written, the heartbeat looks at the tape again")
            raise JobStop(self.messages[-1])

    def _firstToc(self) -> None:
        """Runs right before the first TOC is written: the plan and the keys, no checksum values (they are in the last TOC)."""
        self._written["leading"] = self.toc.seal(self.passphrase, checksums=False)
        Job.Get(self.firstToc).command.feed(self._written["leading"].encode())

    def _lastToc(self) -> None:
        """Runs right before the last TOC is written, when the results of all files are known."""
        if Job.Get(self.firstToc).state is not EntryState.COMPLETED:
            raise JobStop("The first TOC is not on the tape, the tape was not touched")      # what stopped it says why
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

    def queue(self, fingerprint: str = "", seen: dict | None = None) -> List[str]:
        """
        Checks and queues everything. `fingerprint` is that of a look that is done (ReadJob, the REST path `toc`);
        without one the leading TOC is read first and waited for (`Fingerprint.of()`). `seen` is the header of the
        leading TOC that look read: the job reads it again before it writes, and writes nothing on another tape.
        """
        if self.entries:
            raise RuntimeError("This job is queued already")
        self._check()
        self.toc.header.fingerprint = fingerprint or Fingerprint.of(self.drive)

        with Job.lock:      # a job of the tape: it replaces the results of the last one, JobBusy while that one runs
            r: str = Job.NewList(self.toc.header.fingerprint, self.runlist)

            self.drive.Rewind(runlist=r)                    # the first TOC does not wait for any checksum: the tape starts with the first file
            same: str = ""
            if seen is not None:                            # the tape may have been swapped since the look: it is read again
                read: str = self.drive.Read(runlist=r, count=ReadJob.TOC_BLOCKS, affects="first TOC")
                same = Job.Add(Command("true"), runlist=r, dependsOn=self.drive.Rewind(runlist=r), drive=self.drive.id,
                               prepare=lambda: self._sameTape(read, seen), action="CHECK", affects="first TOC")
            self.firstToc = self.drive.Write(runlist=r, dependsOn=same, prepare=self._firstToc, blocksize=TapeDrive.TOC_BLOCK,
                                              affects="first TOC", then=lambda: self._keep("leading"))
            self.folder.queueWrite(self.drive, r)                   # file by file: checksum, then encrypt and write in one pipe
            self.lastToc = self.drive.Write(runlist=r, always=True, prepare=self._lastToc, blocksize=TapeDrive.TOC_BLOCK, affects="last TOC",
                                             then=lambda: self._keep("trailing"))
            self.drive.Rewind(runlist=r, always=True)
            if self.eject:
                self.drive.Eject(runlist=r)                 # only after success: a failed job aborts it

            self._steps = [e for e in Job.queue if e.runlist == r]
            self.entries = [e.id for e in self._steps]
        return self.entries

    def wait(self, timeoutSec: float = 0) -> bool:
        return Job.Wait(self.entries, timeoutSec)

    def cancel(self, abort: bool = False) -> None:
        """
        Ends the write on request. A cancel ends every step; once the tape was written, it rewinds, puts a CANCELLED TOC at
        its begin, which hides every file behind it, and rewinds. An abort only ends: the tape is left invalid.
        ValueError if the job does not run.
        """
        with Job.lock:          # the job may end meanwhile; nothing starts between the end and the new steps
            if self.state != "RUNNING":
                raise ValueError("The job is not running")
            self.ended = "ABORTED" if abort else "CANCELLED"
            Job.Cancel(self._steps, why=self.ended.lower() + " on request")
            first: Entry = next(e for e in self._steps if e.id == self.firstToc)
            if abort or self._hide or not first.command.didRun:
                return
            d: TapeDrive = self.drive
            rewind: str = d.Rewind(runlist=self.runlist, always=True)
            self.cancelledToc: str = d.Write(runlist=self.runlist, dependsOn=rewind, always=True, prepare=self._cancelledToc,
                                             blocksize=TapeDrive.TOC_BLOCK, affects="first TOC", then=lambda: self._keep("cancelled"))
            closing: str = d.Rewind(runlist=self.runlist, always=True)
            self._hide = [Job.Get(i) for i in (rewind, self.cancelledToc, closing)]
            self._steps += self._hide
            self.entries += [rewind, self.cancelledToc, closing]

    def _cancelledToc(self) -> None:
        "Runs right before the CANCELLED TOC goes to the begin of the tape: no files, the fingerprint of the tape"
        self._written["cancelled"] = TableOfContent.empty(self.drive, self.toc.header.fingerprint, TOC_State.CANCELLED).seal()
        Job.Get(self.cancelledToc).command.feed(self._written["cancelled"].encode())

    @property
    def state(self) -> str:
        """
        NEW, RUNNING, COMPLETED or FAILED; REFUSED on another tape than the look read (nothing written); CANCELLED or
        ABORTED once a request ended it, FAILED if a cancel could not hide the files
        """
        if not self._steps:
            return "NEW"
        states = [e.state for e in self._steps]
        if any(s not in Job.FINISHED for s in states):
            return "RUNNING"
        if self._swapped:
            return "REFUSED"
        if self.ended == "CANCELLED" and any(e.state is not EntryState.COMPLETED for e in self._hide):
            return "FAILED"
        if self.ended:
            return self.ended
        return "COMPLETED" if all(s is EntryState.COMPLETED for s in states) else "FAILED"

    def _endedSays(self) -> List[str]:
        "What a request that ended the job did, once it is done"
        state: str = self.state
        if state == "CANCELLED":
            return [self.ENDED["CANCELLED" if self._hide else "UNTOUCHED"]]
        if state == "ABORTED":
            return [self.ENDED["ABORTED"]]
        if self.ended == "CANCELLED" and state == "FAILED":
            failed: Entry = next(e for e in self._hide if e.state is not EntryState.COMPLETED)
            return ["Cancelled on request, but the CANCELLED TOC is not at the begin of the tape (" + failed.action + ": " +
                    (failed.error or " ".join(failed.command.errorLines()) or "exit code " + str(failed.command.exitCode)) +
                    "): the tape is not valid, write it again or format it"]
        return []

    def _asdict(self) -> dict:
        return {
            "runlist": self.runlist,
            "state": self.state,
            "source": self.folder.path,
            "encryption": self.folder.encMode.name,
            "checksum": self.folder.checksumType.name,
            "fingerprint": self.toc.header.fingerprint,
            "drive": self.drive.id,
            "messages": self.messages + self._endedSays(),
            "files": [{"id": f.id, "path": f.path.relPath, "state": f.state.name} for f in self.folder.files],
            "steps": [e._asdict() for e in self._steps],        # each with its parents (depends_on, wait_for) and progress
        }

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)
