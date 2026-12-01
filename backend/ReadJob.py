import json
import os
import uuid
from typing import List

from backend.Command import Command
from backend.Checksum import ChecksumType
from backend.File import File, FileState
from backend.Job import EntryState, Job
from backend.Log import Log, LogEntry
from backend.Mount import Mount
from backend.TableOfContent import TableOfContent, TOC_State
from backend.TapeDrive import TapeDrive

class ReadJob:

    """
    The complete run list of one restore request, in two steps because the operator is asked for
    the passphrase after seeing which tape is loaded:

        open():   rewind -> read the first TOC -> rewind
        queue():  rewind -> read the first TOC -> per file: read, decrypt, checksum in one pipe -> read the last TOC -> compare -> rewind

        >>> job = ReadJob(td, "/data/restore", "/stornvme", tocDir="/data/tocs")
        >>> job.open()                       # the clear text header: which tape is this?
        >>> job.queue("passphrase")          # TOC_WrongPassphrase: nothing was queued, ask again
        >>> job.wait()
        >>> print(job)

    | `ReadJob.`         | Description                                                          |
    |--------------------|----------------------------------------------------------------------|
    | `open()`           | Reads the first TOC from the tape, returns its header (no passphrase); `RuntimeError` if there is none that counts |
    | `queue(passphrase)`| Opens the first TOC, queues the restore, returns the ids (a plain tape needs no passphrase) |
    | `wait(timeout)`    | Blocks until everything is finished, False on timeout                |
    | `state`            | `NEW`, `OPEN`, `RUNNING`, `COMPLETED` or `FAILED`                    |
    | `messages`         | what went wrong, for example that the tape is not valid              |

    The tape is only read from its begin to its end, nothing is skipped or seeked. The first TOC says how many
    files follow, so nothing is ever read behind the last TOC (that would lock the kernel driver, see
    TapeDrive).

    **The last TOC decides whether the files were restored.** It is read last and has to agree with the first
    one about the plan (see `TableOfContent.differences()`) and to be `COMPLETE`. Without it, or if it
    disagrees, the tape is not valid: the job is `FAILED`, whatever the files look like. There is no other
    source for it. The first TOC only says which tape it is, and whether something happened to it already (a
    `FAILED` one is refused at once).

    `queue()` refuses the request if a file to restore exists already, or if the target mount
    is too small. The files go to `<targetDir>/<relPath>`. With `tocDir` both TOCs are kept there in clear text
    when the job is good (`*.first.plain.json`, `*.last.plain.json`): **they contain the keys of every file.**
    A file is only good if the job is `COMPLETED` and `File.state` is `IDLE`, `MISMATCH` means the checksum differs.
    """

    TOC_BLOCKS: int = 4096      # a TOC is read at most that many blocks long (256 MiB of 64K blocks)

    def __init__(self, tapeDrive: TapeDrive, targetDir: str, tocDir: str = ""):
        self.drive: TapeDrive = tapeDrive
        self.targetDir: str = targetDir
        self.tocDir: str = tocDir
        self.runlist: str = str(uuid.uuid4())
        self.entries: List[str] = []
        self.messages: List[str] = []
        self.files: List[File] = []

        self._first: str = ""       # the first TOC as read from the tape
        self._plan: dict = {}       # the same one, opened
        self._passphrase: str = ""  # needed again for the last TOC, dropped afterwards
        self._opened: bool = False

    # === STEP 1: THE TOCS ====================================================

    def _failure(self, entries: List[str]) -> str:
        "Why the job failed: the first step that ran and failed. A step that never started only follows (the failure aborts the runlist)."
        failed: List = [Job.Get(e) for e in entries]
        failed = [e for e in failed if e.state is EntryState.FAILED and not e.always]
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

    def open(self) -> dict:
        if self._opened:
            raise RuntimeError("This job is opened already")
        self.drive.requireTape()

        d: TapeDrive = self.drive
        with Job.lock:      # the fingerprint is not known yet, there is no tape job without one: this one is the host's
            r: str = Job.NewList(Job.host)
            ids: List[str] = [
                d.Rewind(runlist=r),
                d.Read(runlist=r, count=self.TOC_BLOCKS, affects="first TOC"),
                d.Rewind(runlist=r, always=True),
            ]
        Job.Wait(ids)
        self._first = "" if Job.Failed(r) else self._text(ids[1])     # only a cleanly read one counts

        if not self._first:
            why: str = self._failure(ids) if Job.Failed(r) else "the first tape file is not a tbkd TOC"
            raise RuntimeError("Cannot read the first TOC: " + why)
        header: dict = TableOfContent.readHeader(self._first)
        if not header.get("fingerprint"):
            raise RuntimeError("The first TOC has no fingerprint")
        self._compare(header["fingerprint"])
        self._opened = True
        return header

    def _compare(self, fingerprint: str) -> None:
        "The TOC counts. A chip that holds another fingerprint is said, in `messages` and the log, it stops nothing."
        chip: str = TableOfContent.fingerprintOf(self.drive.tape.cartridgeMemory)       # read before the TOC: it was queued first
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

    def _closing(self) -> None:
        self._passphrase = ""       # also after a failure before the last TOC was looked at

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

    def queue(self, passphrase: str = "") -> List[str]:
        if self.entries:
            raise RuntimeError("This job is queued already")
        if not self._opened:
            raise RuntimeError("open() the tape first")

        plan: dict = TableOfContent.open(self._first, passphrase)       # TOC_WrongPassphrase: nothing is queued
        if plan["header"]["state"] == TOC_State.FAILED.name:
            raise ValueError("The job that wrote this tape failed, the tape is not valid")
        if plan["header"]["state"] == TOC_State.BLANK.name:
            raise ValueError("The tape is blank, it holds no files")
        blocksize: str = plan["header"]["blocksize"]
        TapeDrive.blockBytes(blocksize)                                 # ValueError, it goes into a command

        entries: List[dict] = plan["body"]["folder"]["files"]
        self._check(entries)
        files: List[File] = [File.Restore(e, self.targetDir) for e in entries]     # ValueError: nothing is created before this

        with Job.lock:      # a job of the tape: it replaces the results of the last one, JobBusy while that one runs
            r: str = Job.NewList(plan["header"]["fingerprint"], self.runlist)
            d: TapeDrive = self.drive
            self._plan = plan
            self._passphrase = passphrase
            self.files = files

            d.Rewind(runlist=r)
            d.Read("/dev/null", runlist=r, count=self.TOC_BLOCKS, affects="first TOC")      # known already, read past it
            decrypted: List[str] = []
            for f in self.files:
                decrypted.append(f.Read(d, f.path.path, runlist=r, blocksize=blocksize, checksum=True))   # decrypted and summed on the way, "" for an empty plain file
            step = d.Read(runlist=r, count=self.TOC_BLOCKS, affects="last TOC")
            self._lastRead: str = step
            self.lastToc: str = Job.Add(Command("true"), runlist=r, dependsOn=step, prepare=self._lastToc, drive=d.id,
                                        action="CHECK", affects="last TOC")
            for f, ready in zip(self.files, decrypted):     # the checksums are in the last TOC: they are compared when it is read
                f.Validate(runlist=r, dependsOn=self.lastToc, drive=d.id, waitFor=[ready] if ready else None, targetLater=True)
            rewound: str = d.Rewind(runlist=r, always=True)
            Job.Add(Command("true"), runlist=r, waitFor=[rewound, self.lastToc], always=True, prepare=self._closing, drive=d.id,
                    action="CLOSE", affects="restore")

            self.entries = [e.id for e in Job.queue if e.runlist == r]
        return self.entries

    def wait(self, timeoutSec: float = 0) -> bool:
        return Job.Wait(self.entries, timeoutSec)

    @property
    def state(self) -> str:
        if not self.entries:
            return "OPEN" if self._opened else "NEW"
        if any(Job.Get(e).state not in Job.FINISHED for e in self.entries):
            return "RUNNING"
        good: bool = all(Job.Get(e).state is EntryState.COMPLETED for e in self.entries)
        return "COMPLETED" if good and all(f.state is FileState.IDLE for f in self.files) else "FAILED"

    def _asdict(self) -> dict:
        state: str = self.state
        why: List[str] = [self._failure(self.entries)] if state == "FAILED" and Job.Failed(self.runlist) else []
        if state == "FAILED":
            why.append("The files in the target must not be trusted")
        return {
            "runlist": self.runlist,
            "state": state,
            "drive": self.drive.id,
            "target": self.targetDir,
            "messages": self.messages + why,
            "files": [{"id": f.id, "path": f.path.relPath, "state": f.state.name, "messages": f.state_msg} for f in self.files],
        }

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)
