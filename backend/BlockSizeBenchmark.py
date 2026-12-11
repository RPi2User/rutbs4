import json
import re
import uuid
from typing import Dict, List, Tuple

from backend.Job import Entry, EntryState, Job
from backend.TapeDrive import TapeDrive

class BlockSizeBenchmark:

    """
    Measures the write rate per block size from the begin of the tape (destructive on purpose) and picks one: the
    smallest with 90 % of the ideal rate. See docs/backend/BlockSizeBenchmark.md.
    """

    DEFAULT: int = 128 * 1024
    # 128K is the reference and the default: HP asks for 128 KiB at least per transfer. 64K is only the fallback for a drive that takes
    # nothing bigger. 4M is the limit of some HBAs (aic79xx), bigger sizes are for SAS drives from LTO-8 on.
    CANDIDATES: List[int] = [n * 1024 for n in (128, 64, 256, 384, 512, 1024, 4096)]
    FALLBACK: int = 64 * 1024               # measured, but only picked if nothing bigger works
    TOLERANCE: float = 0.1                  # a block size may be 10 % below the ideal rate
    SECONDS: int = 120
    HEAD: int = 20                          # seconds left out: the tape has to spin up and the drive buffer fills
    TAIL: int = 5                           # seconds left out at the end: the flush, the file mark and the spin down
    MIN_SAMPLES: int = 10                   # fewer progress reports in the middle: the whole run is taken
    UNKNOWN_RATE: int = 100 * 10**6         # bytes/s, to size the test if the LTO version has no ideal rate
    NOTHING: str = "Nothing could be measured, 128K is used."
    ONLY_FALLBACK: str = "Warning: only 64K works, no bigger block size."
    WARNING: str = "Warning: only {percent} % of the ideal bandwidth is usable. Is this a half height drive or a worn tape?"
    STATS = re.compile(r"(\d+) bytes [^\r]*?copied, ([\d.]+) s")

    @staticmethod
    def rate(stderr: List[str]) -> float:
        """
        Bytes/s of a write out of what `dd status=progress` said, 0 if it said nothing usable. The spin up and the spin down
        of the tape distort the whole run, so only the middle counts: the slope of the progress reports (one per
        second) without the first `HEAD` and the last `TAIL` seconds. A run too short for that counts as a whole.
        """
        points: List[Tuple[float, int]] = [(float(m.group(2)), int(m.group(1)))
                                           for line in stderr for m in BlockSizeBenchmark.STATS.finditer(line)]
        points = [p for p in points if p[0] > 0]
        if not points:
            return 0
        seconds, size = points[-1]                  # the last line is the result of the whole run
        middle: List[Tuple[float, int]] = [p for p in points[:-1]
                                           if BlockSizeBenchmark.HEAD <= p[0] <= seconds - BlockSizeBenchmark.TAIL]
        if len(middle) < BlockSizeBenchmark.MIN_SAMPLES:
            return size / seconds
        t: float = sum(p[0] for p in middle) / len(middle)
        b: float = sum(p[1] for p in middle) / len(middle)
        spread: float = sum((p[0] - t) ** 2 for p in middle)
        return sum((p[0] - t) * (p[1] - b) for p in middle) / spread if spread else size / seconds

    @staticmethod
    def label(blocksize: int) -> str:
        "262144 -> `256K`, 1048576 -> `1M`"
        return f"{blocksize >> 20}M" if blocksize % (1 << 20) == 0 else f"{blocksize >> 10}K"

    @staticmethod
    def pick(results: Dict[int, float], ideal: float = 0) -> Tuple[int, str]:
        "The rule, see the class doc. `results` is {block size: bytes/s}, `ideal` bytes/s or 0 if unknown."
        if not results:
            return BlockSizeBenchmark.DEFAULT, BlockSizeBenchmark.NOTHING
        bigger: Dict[int, float] = {bs: rate for bs, rate in results.items() if bs > BlockSizeBenchmark.FALLBACK}
        if not bigger:
            return min(results), BlockSizeBenchmark.ONLY_FALLBACK
        results = bigger
        best: float = max(results.values())
        warning: str = ""
        if ideal and best < (1 - BlockSizeBenchmark.TOLERANCE) * ideal:
            warning = BlockSizeBenchmark.WARNING.format(percent=round(100 * best / ideal))
            ideal = 0                           # the best one is the yardstick now
        limit: float = (1 - BlockSizeBenchmark.TOLERANCE) * (ideal or best)
        return min(bs for bs, rate in results.items() if rate >= limit), warning

    def __init__(self, tapeDrive: TapeDrive, seconds: int = SECONDS, size: int = 0, candidates: List[int] | None = None):
        self.drive: TapeDrive = tapeDrive
        tapeDrive.refreshTape()         # a tape may have been inserted since
        self.size: int = size or int((tapeDrive.tape.type.native_rate or self.UNKNOWN_RATE) * seconds)
        self.candidates: List[int] = list(candidates or self.CANDIDATES)
        self.runlist: str = str(uuid.uuid4())
        self.entries: List[str] = []
        self.steps: List[Tuple[int, Entry]] = []    # (block size, the entry of its write), kept: the registry may forget them
        self._steps: List[Entry] = []               # those of `entries`
        self.ended: str = ""                        # CANCELLED or ABORTED, once a request has ended the job

    def queue(self) -> List[str]:
        if self.entries:
            raise RuntimeError("This benchmark is queued already")
        self.drive.requireTape()
        tape = self.drive.tape
        if tape.write_protect:
            raise ValueError("The tape is write protected")

        with Job.lock:      # a list of the drive: the drives measure side by side, a look of the same drive waits
            r: str = Job.NewList(Job.DriveCaller(self.drive.id), self.runlist)
            for bs in self.candidates:
                rewound: str = self.drive.Rewind(runlist=r, always=True)     # without a tape dd would wait for one
                self.steps.append((bs, Job.Get(self.drive.WriteRandom(self.size, bs, runlist=r, dependsOn=rewound, always=True,
                                                                      affects=self.label(bs)))))     # the journal says which one runs
            self.drive.Rewind(runlist=r, always=True)
            self._steps = [e for e in Job.queue if e.runlist == r]
            self.entries = [e.id for e in self._steps]
        return self.entries

    def wait(self, timeoutSec: float = 0) -> bool:
        return Job.Wait(self.entries, timeoutSec)

    def cancel(self, abort: bool = False) -> None:
        """
        Ends the benchmark on request: the candidate that runs and those after it are not measured; a cancel still
        rewinds, an abort only ends. What was measured stays. ValueError if it does not run.
        """
        with Job.lock:
            if self.state != "RUNNING":
                raise ValueError("The job is not running")
            self.ended = "ABORTED" if abort else "CANCELLED"
            Job.Cancel(self._steps, keep=[] if abort else [self._steps[-1].id], why=self.ended.lower() + " on request")

    @property
    def state(self) -> str:
        """
        NEW, RUNNING, then COMPLETED if a candidate was measured, else FAILED: `note` says so, the pick is the default.
        CANCELLED or ABORTED once a request ended it, with what was measured before.
        """
        if not self._steps:
            return "NEW"
        if any(e.state not in Job.FINISHED for e in self._steps):
            return "RUNNING"
        if self.ended:
            return self.ended
        return "COMPLETED" if self.results else "FAILED"

    @property
    def results(self) -> Dict[int, float]:
        out: Dict[int, float] = {}
        for bs, entry in self.steps:
            if entry.state is not EntryState.COMPLETED:
                continue
            measured: float = self.rate(entry.command.stderr)
            if measured:
                out[bs] = measured
        return out

    @property
    def blocksize(self) -> str:
        return self.label(self.pick(self.results, self.drive.tape.type.native_rate)[0])

    @property
    def note(self) -> str:
        return self.pick(self.results, self.drive.tape.type.native_rate)[1]

    def _says(self) -> List[str]:
        "What the client is told once it is done: that a request ended it, or why nothing was measured"
        state: str = self.state
        if state in {"CANCELLED", "ABORTED"}:
            return [state.capitalize() + " on request: what was measured before is kept, the tape needs a format"]
        if state == "FAILED":
            for _, entry in self.steps:
                said: List[str] = entry.command.errorLines()
                if entry.state is EntryState.FAILED and said:
                    return ["Nothing was measured, the first write said: " + said[-1].strip()]
        return []

    def _asdict(self) -> dict:
        ideal: int = self.drive.tape.type.native_rate
        results: Dict[int, float] = self.results
        table: List[dict] = []
        for bs, entry in self.steps:
            row: dict = {"blocksize": self.label(bs), "id": entry.id, "state": entry.state.name}     # `id`: its write in `steps`
            if bs in results:
                row["mib_s"] = round(results[bs] / 2**20, 1)
                if ideal:
                    row["percent_of_ideal"] = round(100 * results[bs] / ideal)
            table.append(row)
        return {
            "runlist": self.runlist,
            "state": self.state,
            "drive": self.drive.id,
            "ideal_mib_s": round(ideal / 2**20, 1),
            "bytes_per_candidate": self.size,
            "results": table,
            "blocksize": self.blocksize,
            "note": self.note,
            "messages": self._says(),
            "steps": [e._asdict() for e in self._steps],        # each with its parents (depends_on) and progress
        }

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)
