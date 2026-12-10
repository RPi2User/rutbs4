import json
import uuid
from typing import List

from backend.CartridgeMemory import CartridgeMemory
from backend.Command import Command
from backend.Job import Entry, EntryState, Job
from backend.Log import Log, LogEntry
from backend.ReadJob import ReadJob
from backend.TableOfContent import TableOfContent, TOC_State
from backend.TapeDrive import TapeDrive

class FormatJob:

    """
    The format of a tape: a `BLANK` TOC at its begin, which ends what was on it. `queue()` returns at once; the
    fingerprint is decided when the drive gets to the TOC: that of the chip, else a new one, which an empty chip gets
    once the TOC is on the tape. The job keeps its entries. See docs/backend/FormatJob.md.
    """

    def __init__(self, tapeDrive: TapeDrive, tocDir: str = "") -> None:
        self.drive: TapeDrive = tapeDrive
        self.tocDir: str = tocDir
        self.runlist: str = str(uuid.uuid4())
        self.entries: List[str] = []
        self.messages: List[str] = []
        self.fingerprint: str = ""          # of the TOC, once it is sealed
        self.header: dict = {}              # of the BLANK TOC, once it is sealed

        self._steps: List[Entry] = []       # rewind, write, rewind, check: those of `entries`
        self._chip: Entry | None = None     # the write of an empty chip, queued by the check
        self._memory: CartridgeMemory | None = None     # the chip of the tape, its read queued before the job
        self._written: str = ""             # the entry of the TOC
        self.ended: str = ""                # CANCELLED or ABORTED, once a request has ended the job
        self._sealed: str = ""

    def queue(self) -> List[str]:
        """
        Queues the format and returns at once: `state` is RUNNING, then COMPLETED with `fingerprint`, or FAILED with the
        reason in `messages`. ValueError without a usable tape or with a write protected one, JobBusy while a job of
        the drive runs.
        """
        if self.entries:
            raise RuntimeError("This format is queued already")
        self.drive.requireTape()            # queues the read of the chip: it is done when the drive gets to the TOC
        if self.drive.tape.write_protect:
            raise ValueError("The tape is write protected")

        d: TapeDrive = self.drive
        with Job.lock:      # a list of the drive: the drives format side by side, a look of the same drive waits
            r: str = Job.NewList(Job.DriveCaller(d.id), self.runlist)
            self._memory = d.tape.cartridgeMemory
            rewind: str = d.Rewind(runlist=r)
            self._written = d.Write(runlist=r, dependsOn=rewind, prepare=self._seal, blocksize=TapeDrive.TOC_BLOCK,
                                    affects="first TOC", then=self._keep)
            closing: str = d.Rewind(runlist=r, always=True)
            Job.Add(Command("true"), runlist=r, waitFor=[closing], always=True, prepare=self._claim, drive=d.id,
                    action="CHECK", affects="cartridge memory")
            self._steps = [e for e in Job.queue if e.runlist == r]
            self.entries = [e.id for e in self._steps]
        return self.entries

    def _seal(self) -> None:
        "Runs right before the TOC is written, the chip is read by then: its fingerprint, else a new one."
        memory: CartridgeMemory = self._memory      # type: ignore
        fingerprint: str = TableOfContent.fingerprintOf(memory)
        if memory.known and memory.fingerprint and not fingerprint:
            message: str = ("The cartridge memory holds " + repr(memory.fingerprint) + ", which is no fingerprint: only the TOC gets one")
            self.messages.append(message)
            Log.get("TAPE").warning(LogEntry("FORMAT", self.drive.id, details=(message,)))

        toc: TableOfContent = TableOfContent.empty(self.drive, fingerprint, TOC_State.BLANK)     # a new fingerprint if there is none
        self._sealed = toc.seal()
        self.fingerprint, self.header = toc.header.fingerprint, toc.header._asdict()
        Job.Get(self._written).command.feed(self._sealed.encode())

    def _keep(self) -> None:
        "The TOC into the library, once it is on the tape; a failure is logged by Job and changes nothing"
        if self.tocDir:
            TableOfContent.keep(self.tocDir, self._sealed, "leading")

    def _claim(self) -> None:
        "Runs when the TOC is written and rewound: an empty chip gets its fingerprint. A chip that holds anything is never written."
        memory: CartridgeMemory = self._memory      # type: ignore
        if Job.Failed(self.runlist) or not self.fingerprint or not memory.known or memory.fingerprint:
            return
        try:
            self._chip = Job.Get(memory.format(runlist=self.runlist, fingerprint=self.fingerprint))
        except (RuntimeError, ValueError) as ex:        # the chip is optional: it is said, it stops nothing
            self.messages.append("The cartridge memory gets no fingerprint, only the TOC has it: " + str(ex))

    def wait(self, timeoutSec: float = 0) -> bool:
        if not Job.Wait(self.entries, timeoutSec):
            return False
        chip: Entry | None = self._chip     # queued by the check, before it ended
        return chip is None or chip.state in Job.FINISHED or Job.Wait([chip.id], timeoutSec)

    def cancel(self, abort: bool = False) -> None:
        "Ends the format on request: a cancel still rewinds, an abort only ends. Either way the tape needs a format. ValueError if it does not run."
        with Job.lock:
            if self.state != "RUNNING":
                raise ValueError("The job is not running")
            self.ended = "ABORTED" if abort else "CANCELLED"
            Job.Cancel(self.runlist, keep=[] if abort else [e.id for e in self._steps if e.always], why=self.ended.lower() + " on request")

    @property
    def state(self) -> str:
        """
        NEW; RUNNING, also while the chip is written; COMPLETED once the BLANK TOC is on the tape and rewound, else
        FAILED. The chip does not count. CANCELLED or ABORTED once a request ended it.
        """
        if not self._steps:
            return "NEW"
        if any(e.state not in Job.FINISHED for e in self._steps + ([self._chip] if self._chip else [])):
            return "RUNNING"
        if self.ended:
            return self.ended
        return "COMPLETED" if all(e.state is EntryState.COMPLETED for e in self._steps) else "FAILED"

    def _chipSays(self) -> List[str]:
        "What became of the write of an empty chip, once it is done"
        chip: Entry | None = self._chip
        if chip is None or chip.state not in Job.FINISHED or self._memory is None:
            return []
        if chip.state is not EntryState.COMPLETED:
            return ["The cartridge memory took no fingerprint, only the TOC has it: " + self._memory.error]
        if self._memory.fingerprint != self.fingerprint:
            return ["The cartridge memory did not keep the fingerprint, only the TOC has it"]
        return []

    def _asdict(self) -> dict:
        state: str = self.state
        why: List[str] = ([ReadJob._failure(self._steps)] if state == "FAILED" else
                          [state.capitalize() + " on request: the tape needs a format"] if self.ended else [])
        return {
            "runlist": self.runlist,
            "state": state,
            "drive": self.drive.id,
            "fingerprint": self.fingerprint,
            "header": self.header,
            "messages": self.messages + self._chipSays() + why,
            "steps": [e._asdict() for e in self._steps + ([self._chip] if self._chip else [])],    # each with its parents and progress
        }

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)
