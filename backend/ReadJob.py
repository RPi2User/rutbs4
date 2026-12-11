import json
import os
import uuid
from typing import List

from backend.Command import Command
from backend.Checksum import ChecksumType
from backend.File import File, FileState
from backend.Job import Entry, EntryState, Job, JobBusy, JobStop
from backend.Log import Log, LogEntry
from backend.Mount import Mount
from backend.Tape import Tape
from backend.TableOfContent import TableOfContent, TOC_State
from backend.TapeDrive import TapeDrive

class ReadJob:

    """
    The restore of a whole tape, in two steps: `look()` reads the leading TOC (no passphrase; `open()` waits for it),
    `queue(passphrase)` restores every file and lets the trailing TOC decide. The job keeps its entries: what it says
    does not depend on the registry. See docs/backend/ReadJob.md.
    """

    TOC_BLOCKS: int = 4096      # a TOC is read at most that many blocks long (256 MiB of 64K blocks)
    BIG_BLOCKS: str = "Cannot allocate memory"     # what dd says (LC_ALL=C) of a block larger than its buffer
    UNCHECKED: str = "The files were not compared with their checksums: validate was false"
    ENDED: dict = {"CANCELLED": "Cancelled on request: the files read to their end are kept, unchecked; the others were removed",
                   "ABORTED": "Aborted on request: the files in the target must not be trusted"}

    def __init__(self, tapeDrive: TapeDrive, targetDir: str = "", tocDir: str = ""):
        self.drive: TapeDrive = tapeDrive
        self.targetDir: str = targetDir     # needed by `queue()` only: a look at the tape has none
        self.tocDir: str = tocDir
        self.runlist: str = str(uuid.uuid4())
        self.entries: List[str] = []
        self.messages: List[str] = []
        self.files: List[File] = []
        self.header: dict = {}              # of the leading TOC, once it is read
        self.fingerprint: str = ""          # of the tape, once the leading TOC is read: that of the chip if it has one
        self.tape: Tape | None = None       # the tape it looked at: the drive replaces it when it finds another one

        self._look: List[Entry] = []        # rewind, read, rewind, check of the leading TOC
        self._lookList: str = ""            # their runlist, a job of the host
        self._steps: List[Entry] = []       # those of `entries`
        self._first: str = ""       # the first TOC as read from the tape
        self._plan: dict = {}       # the same one, opened
        self._passphrase: str = ""  # needed again for the last TOC, dropped afterwards
        self._opened: bool = False
        self.validate: bool = True          # compare every file with its checksum; false only if the request says so
        self.ended: str = ""                # CANCELLED or ABORTED, once a request has ended the job
        self._swapped: bool = False         # the leading TOC on the tape was another one than the look read: REFUSED

    # === STEP 1: THE TOCS ====================================================

    @staticmethod
    def _failure(entries: List[Entry]) -> str:
        "Why the job failed: the first step that ran and failed. A step that never started only follows (the failure aborts the runlist)."
        failed: List[Entry] = [e for e in entries if e.state is EntryState.FAILED and not e.always]
        for entry in sorted(failed, key=lambda e: not e.command.didRun):       # stable: queue order within each group
            return entry.error or " ".join(entry.command.errorLines()) or ("exit code " + str(entry.command.exitCode) + ": " + entry.command.cmd)
        return "unknown"

    @staticmethod
    def _text(entry: str) -> str:
        "The TOC that the read step `entry` has read, `\"\"` if it is not one."
        try:
            text: str = TapeDrive.Text(entry)
            TableOfContent.readHeader(text)
            return text
        except (LookupError, ValueError):      # not read, not text, not JSON, not a tbkd TOC
            return ""

    @staticmethod
    def otherTape(read: str, seen: dict) -> str:
        "Why the leading TOC that the read step `read` has read is not the one with the header `seen`, `\"\"` if it is: the tape was swapped"
        text: str = ReadJob._text(read)
        header: dict = TableOfContent.readHeader(text) if text else {}
        if header == seen:
            return ""
        return ("The tape in the drive is not the one the look read (its leading TOC is " +
                (str(header.get("fingerprint")) + " of " + str(header.get("created")) if header else "none") + ")")

    def look(self) -> List[str]:
        """
        Queues the look at the leading TOC and returns at once: `state` is RUNNING, then OPEN with `header`, or FAILED
        with the reason in `messages`. ValueError without a usable tape, JobBusy while another look of the drive runs.
        """
        if self._look:
            raise RuntimeError("This job has looked at the tape already")
        self.drive.requireTape()
        self.tape = self.drive.tape

        d: TapeDrive = self.drive
        with Job.lock:      # the fingerprint is not known yet, there is no tape job without one: this one is the drive's
            r: str = Job.NewList(Job.DriveCaller(d.id))
            ids: List[str] = [
                d.Rewind(runlist=r),
                d.Read(runlist=r, count=self.TOC_BLOCKS, affects="first TOC"),
                d.Rewind(runlist=r, always=True),
            ]
            ids.append(Job.Add(Command("true"), runlist=r, waitFor=ids[1:], always=True, prepare=self._firstToc, drive=d.id,
                               action="CHECK", affects="first TOC"))
            self._lookList = r
            self._look = [Job.Get(i) for i in ids]
        return ids

    def _firstToc(self) -> None:
        """
        Runs when the look is over, however it went: the leading TOC, or why there is none. Only a cleanly read one
        counts. A tape without one is not a failure of the job, it needs a format.
        """
        failed: bool = Job.Failed(self._lookList)
        text: str = "" if failed else self._text(self._look[1].id)
        header: dict = TableOfContent.readHeader(text) if text else {}
        if not text:
            why: str = self._failure(self._look) if failed else "the first tape file is not a tbkd TOC"
            if self.BIG_BLOCKS in why:
                why = ("the first tape file is not a tbkd TOC, its blocks are larger than " + TapeDrive.TOC_BLOCK +
                       " (a block size benchmark writes such)")
            self.messages.append("Cannot read the first TOC: " + why)
        elif not header.get("fingerprint"):
            self.messages.append("The first TOC has no fingerprint")
        else:
            self._first, self.header, self._opened = text, header, True
            self._compare(header["fingerprint"])
            stopped: str = TableOfContent.stopped(self.tocDir, header)
            if stopped:
                self.messages.append("The tape is not valid, " + stopped)

    @classmethod
    def after(cls, look: "ReadJob", targetDir: str) -> "ReadJob":
        "A restore that starts from a look that is done: what it found is not read again, and the look stays open for the next request."
        if look.state != "OPEN":
            raise RuntimeError("The look found no leading TOC")
        job: ReadJob = cls(look.drive, targetDir, look.tocDir)
        job._look, job._lookList, job._first, job._opened = look._look, look._lookList, look._first, True
        job.header, job.fingerprint, job.tape, job.messages = look.header, look.fingerprint, look.tape, list(look.messages)
        return job

    def open(self) -> dict:
        "The look, waited for: the header of the leading TOC. RuntimeError with the reason if there is none."
        Job.Wait(self.look())
        if not self._opened:
            raise RuntimeError(self.messages[0] if self.messages else "The first TOC was not checked: " + self._look[-1].error)
        return self.header

    def _compare(self, fingerprint: str) -> None:
        "The TOC counts. A chip that holds another fingerprint is said, in `messages` and the log, it stops nothing; a write takes it."
        chip: str = TableOfContent.fingerprintOf(self.drive.tape.cartridgeMemory)       # read before the TOC: it was queued first
        self.fingerprint = chip or fingerprint
        if chip and chip != fingerprint:
            message: str = ("The fingerprint of the first TOC is " + fingerprint + ", that of the cartridge memory " + chip +
                            ": a write takes that of the cartridge memory")
            self.messages.append(message)
            Log.get("TAPE").warning(LogEntry("COMPARE", self.drive.id, state="DIFFERENT", details=(message,)))

    # === STEP 2: THE FILES ===================================================

    def _keep(self, first: dict, last: dict) -> None:
        """Both TOCs in clear text into the library, readable for the owner only."""
        TableOfContent.keep(self.tocDir, json.dumps(first, indent=2), "leading.plain")
        TableOfContent.keep(self.tocDir, json.dumps(last, indent=2), "trailing.plain")

    def _check(self, entries: List[dict]) -> None:
        total: int = sum(e["size"] for e in entries)
        for e in entries:
            File.encryptionOf(e)            # ValueError: a key that is none, nothing is created in the target
            if os.path.lexists(os.path.join(self.targetDir, e["path"]["rel_path"])):
                raise ValueError("'" + e["path"]["rel_path"] + "' exists already in " + self.targetDir)

        target: Mount | None = Mount.of(self.targetDir)
        if target is not None and total > target.avail:
            raise ValueError("The target has " + str(target.avail) + " bytes free, the files are " + str(total) + " bytes")

    def _make(self, entries: List[dict]) -> List[File]:
        "The target files, empty. ValueError or OSError if one cannot be made: those made before it are removed again."
        files: List[File] = []
        try:
            for e in entries:
                files.append(File.Restore(e, self.targetDir))
        except (ValueError, OSError):
            self._remove(files)
            raise
        return files

    @staticmethod
    def _remove(files: List[File]) -> None:
        "Files of a restore that is not queued after all"
        for f in files:
            try:
                f.remove()
            except OSError:
                pass        # it said so in its state_msg; the refusal counts

    def _closing(self) -> None:
        self._passphrase = ""       # also after a failure before the last TOC was looked at
        if self.ended or self._swapped:     # a cancel, or another tape: an abort does not get here
            for f in self.files:
                if not self._readToItsEnd(f):
                    try:
                        f.remove()
                    except OSError as ex:
                        self.messages.append("Not removed: " + f.path.relPath + ": " + str(ex))

    def _readToItsEnd(self, f: File) -> bool:
        "Its read is done, or it has none (an empty plain file is complete as it was made)"
        return all(e.state is EntryState.COMPLETED for phase, e in f.entries if phase is FileState.READ)

    def _lastToc(self) -> None:
        """Runs after the last TOC was read and decides: only with a good one the files were restored."""
        try:
            text: str = self._text(self._lastRead)
            if not text:
                raise RuntimeError("the last tape file is not a tbkd TOC")
            last: dict = TableOfContent.open(text, self._passphrase)
            differences: List[str] = TableOfContent.differences(self._plan, last)
            if differences:
                raise RuntimeError("the first and the last TOC disagree: " + "; ".join(differences))
            if last["header"]["state"] != TOC_State.COMPLETE.name:
                raise RuntimeError("the job that wrote this tape did not complete")
            for entry, file in zip(last["body"]["folder"]["files"], self.files):        # the first TOC has no checksum values
                if file.cksum.type is not ChecksumType.NONE and not entry["cksum"]["value"]:
                    raise RuntimeError("the last TOC has no checksum for " + file.path.relPath)
                file.cksum.validation_target = entry["cksum"]["value"]
        except Exception as ex:
            raise RuntimeError("The tape is not valid: " + str(ex)) from ex
        finally:
            self._passphrase = ""
        if self.tocDir:
            try:
                self._keep(self._plan, last)
            except (OSError, ValueError) as ex:      # the tape is good, only the copy is missing
                message: str = "The TOCs are not in the library: " + str(ex)
                self.messages.append(message)
                Log.get("TOC").error(LogEntry("KEEP", "TOCs", state="FAILED", details=(message,)))

    def queue(self, passphrase: str = "", validate: bool = True) -> List[str]:
        "Restores every file. `validate=False` compares no checksum, which the request may ask for; the trailing TOC still decides."
        if self.entries:
            raise RuntimeError("This job is queued already")
        if not self._opened:
            raise RuntimeError("open() the tape first")
        if not self.targetDir:
            raise ValueError("No target directory")

        plan: dict = TableOfContent.open(self._first, passphrase)       # TOC_WrongPassphrase: nothing is queued
        if plan["header"]["state"] == TOC_State.FAILED.name:
            raise ValueError("The job that wrote this tape failed, the tape is not valid")
        if plan["header"]["state"] == TOC_State.CANCELLED.name:
            raise ValueError("The write of this tape was cancelled, the tape is not valid")
        if plan["header"]["state"] == TOC_State.BLANK.name:
            raise ValueError("The tape is blank, it holds no files")
        stopped: str = TableOfContent.stopped(self.tocDir, plan["header"])
        if stopped:
            raise ValueError("The tape is not valid, " + stopped)
        blocksize: str = plan["header"]["blocksize"]
        TapeDrive.blockBytes(blocksize)                                 # ValueError, it goes into a command

        entries: List[dict] = plan["body"]["folder"]["files"]
        self._check(entries)
        files: List[File] = self._make(entries)
        if not validate:
            for f in files:
                f.cksum.setType(ChecksumType.NONE)      # no checksum in the pipe, nothing to compare

        with Job.lock:      # a job of the tape: it replaces the results of the last one, JobBusy while that one runs
            try:
                r: str = Job.NewList(plan["header"]["fingerprint"], self.runlist)
            except JobBusy:
                self._remove(files)
                raise
            d: TapeDrive = self.drive
            self.validate = validate
            if not validate:
                self.messages.append(self.UNCHECKED)
            self._plan = plan
            self._passphrase = passphrase
            self.files = files

            d.Rewind(runlist=r)
            first: str = d.Read(runlist=r, count=self.TOC_BLOCKS, affects="first TOC")     # known already: the tape may have been swapped since
            same: str = Job.Add(Command("true"), runlist=r, dependsOn=first, drive=d.id, prepare=lambda: self._sameTape(first),
                                action="CHECK", affects="first TOC")
            decrypted: List[str] = []
            for f in self.files:        # in the order of the drive: the first waits for the check, the others for the first
                decrypted.append(f.Read(d, f.path.path, runlist=r, dependsOn=same, blocksize=blocksize, checksum=True))   # decrypted and summed on the way, "" for an empty plain file
            step = d.Read(runlist=r, count=self.TOC_BLOCKS, affects="last TOC")
            self._lastRead: str = step
            self.lastToc: str = Job.Add(Command("true"), runlist=r, dependsOn=step, prepare=self._lastToc, drive=d.id,
                                        action="CHECK", affects="last TOC")
            for f, ready in zip(self.files, decrypted):     # the checksums are in the last TOC: they are compared when it is read
                f.Validate(runlist=r, dependsOn=self.lastToc, drive=d.id, waitFor=[ready] if ready else None, targetLater=True)
            rewound: str = d.Rewind(runlist=r, always=True)
            Job.Add(Command("true"), runlist=r, waitFor=[rewound, self.lastToc], always=True, prepare=self._closing, drive=d.id,
                    action="CLOSE", affects="restore")

            self._steps = [e for e in Job.queue if e.runlist == r]
            self.entries = [e.id for e in self._steps]
        return self.entries

    def wait(self, timeoutSec: float = 0) -> bool:
        return Job.Wait(self.entries, timeoutSec)

    def cancel(self, abort: bool = False) -> None:
        """
        Ends the look or the restore on request. A cancel keeps the closing steps: the rewind, and the check of the look
        or the close of the restore, which removes the files not read to their end. An abort keeps nothing, the target
        stays as it is. ValueError if the job does not run.
        """
        with Job.lock:          # the job may end meanwhile
            if self.state != "RUNNING":
                raise ValueError("The job is not running")
            steps: List[Entry] = self._steps or self._look
            self.ended = "ABORTED" if abort else "CANCELLED"
            if abort:
                self._passphrase = ""
            Job.Cancel(steps, keep=[] if abort else [e.id for e in steps if e.always], why=self.ended.lower() + " on request")

    @property
    def state(self) -> str:
        """
        NEW; the look: RUNNING, then OPEN, or FAILED without a leading TOC; the restore: RUNNING, COMPLETED or FAILED,
        REFUSED on another tape than the look read (nothing read). CANCELLED or ABORTED once a request ended it.
        """
        if not self._steps:
            if not self._look:
                return "NEW"
            if self._look[-1].state not in Job.FINISHED:
                return "RUNNING"
            return "OPEN" if self._opened else self.ended or "FAILED"
        if any(e.state not in Job.FINISHED for e in self._steps):
            return "RUNNING"
        if self._swapped:
            return "REFUSED"
        if self.ended:
            return self.ended
        good: bool = all(e.state is EntryState.COMPLETED for e in self._steps)
        return "COMPLETED" if good and all(f.state is FileState.IDLE for f in self.files) else "FAILED"

    def _asdict(self) -> dict:
        state: str = self.state
        why: List[str] = []
        if state == "FAILED" and self._steps:
            failed: bool = any(e.state is EntryState.FAILED and not e.always for e in self._steps)
            why = ([self._readFailure() or self._failure(self._steps)] if failed else []) + ["The files in the target must not be trusted"]
        elif state in self.ENDED and self._steps:
            why = [self.ENDED[state]]
        elif state == "FAILED" and not self.messages:       # the check of the leading TOC broke itself
            why = ["The first TOC was not checked: " + self._look[-1].error]
        return {
            "runlist": self.runlist if self._steps else self._lookList,
            "state": state,
            "drive": self.drive.id,
            "target": self.targetDir,
            "validate": self.validate,
            "header": self.header,
            "messages": self.messages + why,
            "files": [{"id": f.id, "path": f.path.relPath, "state": self._fileState(f), "messages": f.state_msg} for f in self.files],
            "steps": [e._asdict() for e in self._steps or self._look],     # those of `runlist`, each with its parents and progress
        }

    def _sameTape(self, first: str) -> None:
        "Runs before the first file is read: the leading TOC on the tape is still the one the look read, else the job ends"
        other: str = self.otherTape(first, self.header)
        if other:
            self._swapped = True
            self.drive.recheck()
            self.messages.append(other + ": nothing was read, the heartbeat looks at the tape again")
            raise JobStop(self.messages[-1])

    def _readFailure(self) -> str:
        "The first file whose read failed, with how far it came: a tape whose write was stopped ends inside a file. `\"\"` if none."
        for f in self.files:
            read: Entry | None = next((e for phase, e in f.entries if phase is FileState.READ), None)
            if read is None or read.state is not EntryState.FAILED or read.ended or not read.command.didRun:
                continue
            try:
                got: int = os.path.getsize(f.path.path)
            except OSError:
                got = 0
            lines: List[str] = [l.strip() for l in read.command.errorLines() if l.strip()]
            said: str = lines[0] if lines else "exit code " + str(read.command.exitCode)      # the first: what went wrong, not the trace
            return ("Reading " + f.path.relPath + " stopped after " + str(got) + " of " + str(f.size) + " bytes (" + said +
                    "): the write of this tape was stopped, or the drive cannot read it")
        return ""

    def _fileState(self, f: File) -> str:
        "UNCHECKED: kept by a cancel, read to its end but not compared"
        unchecked: bool = self.ended == "CANCELLED" and f.state is FileState.ERROR and self._readToItsEnd(f)
        return "UNCHECKED" if unchecked else f.state.name

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)
