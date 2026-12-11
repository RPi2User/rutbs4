import json
import logging
from functools import wraps
import os
import re
from typing import List, Tuple
from enum import Enum

from backend.CallCommand import CallCommand
from backend.Command import Command
from backend.Encryption import E_Mode, Encryption
from backend.Job import Entry, EntryState, Job
from backend.Log import Log, LogEntry

from backend.TD_Ioctl import TD_Ioctl
from backend.CartridgeMemory import CartridgeMemory
from backend.Tape import Tape, E_Tape

log = Log.get("TAPE")

class TD_State(Enum):
    IDLE = 0
    QUEUED = 1      # orders wait in the Job queue
    REWIND = 2 
    EJECT = 3
    WRITE = 4
    READ = 5
    LOAD = 6        # a cartridge is loaded
    READ_ATTRIBUTES = 7     # the chip of the cartridge is read (CartridgeMemory)
    WRITE_ATTRIBUTES = 8    # and written
    ERROR = -1      # the last finished order failed
    NO_TAPE = -2    # the last rewind / eject found no tape
    BUSY = -3       # the last rewind / eject found the device opened by somebody else
    NOT_READY = -4  # the last rewind found the drive not ready: loading or unloading a tape, or a fault
    UNLOADED = -5   # the last rewind found a cartridge in the drive that is not loaded
    RESERVED = -6   # the last order was refused: somebody else holds the reservation of the drive

class TapeDrive:

    """
    One tape drive. Its steps (`Rewind`, `Eject`, `Load`, `Write`, `Read`, `WriteRandom`) are Job entries under `id`,
    run strictly in order; the drive keeps them until it has taken over their results. Every `dd` flag has a reason,
    see docs/backend/TapeDrive.md.
    """

    SYSFS: str = "/sys/class/scsi_tape"
    ASK_TIMEOUT: float = 2          # seconds to wait for the drive when it is asked something, a hung one must not hang us
    TOC_BLOCK: str = "64K"          # a TOC is read before its header (the block size of the files) is known
    EXPECTED_MS: dict = {TD_State.REWIND: 90_000, TD_State.EJECT: 20_000, TD_State.LOAD: 15_000}     # for the progress, measured on LTO-3 and LTO-8
    DEADLINE_MS: dict = {TD_State.REWIND: 600_000, TD_State.EJECT: 600_000, TD_State.LOAD: 300_000}   # a hung drive does not hold the queue for ever
    FAILURES: dict = {TD_Ioctl.NO_MEDIUM: TD_State.NO_TAPE, TD_Ioctl.BUSY: TD_State.BUSY,
                      TD_Ioctl.NOT_READY: TD_State.NOT_READY, TD_Ioctl.UNLOADED: TD_State.UNLOADED,
                      TD_Ioctl.RESERVED: TD_State.RESERVED}    # exit code of a rewind, eject or load
    WORKING: dict = {s.name: s for s in (TD_State.REWIND, TD_State.EJECT, TD_State.WRITE, TD_State.READ, TD_State.LOAD,
                                         TD_State.READ_ATTRIBUTES, TD_State.WRITE_ATTRIBUTES)}   # the action of a running entry

    @staticmethod
    def sysfsRead(path: str, attribute: str, root: str = SYSFS) -> str:
        """What the kernel says about a /dev/nstX device (e.g. 'wwid', 'vendor'), '' if it says nothing."""
        if not path:
            return ""
        try:
            with open(os.path.join(root, os.path.basename(path), "device", attribute)) as f:
                return f.read().strip()
        except OSError:
            return ""

    def __init__(self, path: str, generic_path: str, blocksize: str = "128K",
                 paths: List[Tuple[str, str]] | None = None, wwid: str = "", reserve: bool = False):
        self.path: str = path
        self.generic_path: str = generic_path
        self.paths: List[Tuple[str, str]] = paths or [(path, generic_path)]     # all (nst, sg) pairs of this drive, the first one is used
        self.wwid: str = wwid or self.sysfsRead(path, "wwid")                   # the same on every path of one drive
        self.vendor: str = ""
        self.model: str = ""
        self.serial: str = ""
        self.blocksize: str = blocksize
        self.error: str = ""                            # why the drive was not asked successfully, "" if it was
        self._warned: str = ""                          # the error that is in the log already
        self._released: bool = False                    # the operator gave the drive back: it is not reserved again
        self.reservation: dict = {}                     # who holds the drive, see `refreshDrive()`, empty if it does not say
        self._tape: Tape = Tape()
        self.command: Command | None = None             # the last Command of the drive
        self.entries: List[Tuple[TD_State, Entry]] = [] # (step, its Job entry) until the result is taken over, in the order added
        self._failed: TD_State | None = None            # what the last finished step found, None if it went well
        self._why: str = ""                             # and why, what `error` shows while the drive says so
        self._state: TD_State = TD_State.IDLE
        self._gather: bool = False                      # a load finished, or a job found another tape: ask what tape it is when the drive is idle
        self.refreshDrive()
        if reserve:             # before the tape is asked: that queues the reading of the chip, and a drive with an order is not asked
            self.reserve()
        self.refreshTape()
        log.debug(LogEntry("FOUND", self.id, details=(f"{self.vendor} {self.model}, serial {self.serial}, path {self.path}, "
                                                      f"{len(self.paths)} path(s)",)))

    @property
    def id(self) -> str:
        """The wwid, else the path: one id, and so one queue, for every path of a drive."""
        return self.wwid or self.path

    @property
    def tape(self) -> Tape:
        "The tape as it is now: a step that finished meanwhile is taken over first."
        self.refresh()
        return self._tape

    @property
    def state(self) -> TD_State:
        self.refresh()
        return self._state

    # === THE STEPS ===========================================================

    def Rewind(self, **queue) -> str:
        return self._queue(TD_State.REWIND, self._ioctl("rewind"), **queue)

    def Eject(self, **queue) -> str:
        return self._queue(TD_State.EJECT, self._ioctl("eject"), **queue)

    def Load(self, **queue) -> str:
        "Loads a cartridge that sits in the drive but is not loaded. A drive that loads by itself does not need it."
        return self._queue(TD_State.LOAD, self._ioctl("load"), **queue)

    def _ioctl(self, operation: str) -> Command:
        return CallCommand(getattr(TD_Ioctl, operation), self.path)

    def Write(self, source: str = "", size: int = -1, blocksize: str = "", through: Encryption | None = None, **queue) -> str:
        """
        One tape file from `source`, or from the standard input a `prepare` hook feeds (a TOC). `through` encrypts on the
        way, in one `pipefail` pipe.
        """
        out: str = " of=" + Command.quote(self.path) + " iflag=fullblock conv=nocreat status=none bs=" + (blocksize or self.blocksize)
        env: dict = {"LC_ALL": "C"}
        if not source:
            cmd: Command = Command("dd" + out, env=env, stdin=b"")
        elif through is None or through.mode is E_Mode.NONE:
            cmd = Command("dd if=" + Command.quote(source) + out, filesize=size, env=env)
        else:
            cmd = self._pipe(through.filter() + " < " + Command.quote(source) + " | dd" + out, size, {**env, **through.env})
        return self._queue(TD_State.WRITE, cmd, **queue)

    @staticmethod
    def _pipe(pipeline: str, size: int, env: dict) -> Command:
        "A pipe ends with the exit code of the last program, `pipefail` makes it fail if any program of it fails (needs bash)."
        return Command("bash -o pipefail -c " + Command.quote(pipeline), filesize=size, env=env)

    def WriteRandom(self, size: int, blocksize: int, **queue) -> str:
        """
        About `size` bytes of incompressible test data (AES-CTR over zeros, a throw-away key from the
        environment) in blocks of `blocksize` bytes, for the block size benchmark. `dd` reports the speed and once
        per second the progress on stderr.
        """
        count: int = -(-size // blocksize)      # rounded up, the block size is what is tested
        cmd: Command = Command("openssl enc -aes-128-ctr -pbkdf2 -pass env:TBKD_BENCH_KEY < /dev/zero 2>/dev/null | " +
                               "dd of=" + Command.quote(self.path) + " iflag=fullblock conv=nocreat status=progress bs=" + str(blocksize) + " count=" + str(count),
                               filesize=count * blocksize, env={"TBKD_BENCH_KEY": os.urandom(16).hex(), "LC_ALL": "C"})
        return self._queue(TD_State.WRITE, cmd, **queue)

    def Read(self, target: str = "", size: int = -1, count: int = 0, blocksize: str = "", through: Encryption | None = None,
             checksum: str = "", **queue) -> str:
        """
        The next tape file into `target`, or as the output of the step (a TOC, see `Text()`). `count` limits the blocks,
        `through` decrypts and `checksum` (a program) sums the bytes in the same pipe.
        """
        # No iflag=fullblock: it reads on behind the file mark. A buffer bigger than the written block is harmless.
        read: str = " status=none bs=" + (blocksize or self.TOC_BLOCK) + (" count=" + str(count) if count else "")
        env: dict = {"LC_ALL": "C"}
        plain: bool = through is None or through.mode is E_Mode.NONE
        if not target:
            cmd: Command = Command("dd if=" + Command.quote(self.path) + read, filesize=size, raw=True, env=env)
        elif plain and not checksum:
            cmd = Command("dd if=" + Command.quote(self.path) + " of=" + Command.quote(target) + read, filesize=size, env=env)
        else:
            stages: List[str] = ["dd if=" + Command.quote(self.path) + read]
            if through is not None and not plain:
                stages.append(through.filter(decrypt=True))
                env.update(through.env)
            stages += ["tee " + Command.quote(target), checksum] if checksum else []
            cmd = self._pipe(" | ".join(stages) + ("" if checksum else " > " + Command.quote(target)), size, env)
        return self._queue(TD_State.READ, cmd, **queue)

    @staticmethod
    def Text(entry: str) -> str:
        "What a `Read()` without target has read, as text. `\"\"` if there is nothing."
        stdout: List[str] = Job.Get(entry).command.stdout
        return bytes.fromhex(stdout[0]).decode("utf-8", errors="replace") if stdout else ""

    @staticmethod
    def blockBytes(blocksize: str) -> int:
        "`256K` -> 262144. It may come from the header of a tape and ends up in a command: nothing else is accepted."
        found = re.fullmatch(r"(\d{1,9})([KM]?)", blocksize)
        if not found or int(found.group(1)) == 0:
            raise ValueError("Not a block size: " + repr(blocksize))
        return int(found.group(1)) * {"": 1, "K": 1 << 10, "M": 1 << 20}[found.group(2)]

    # === STATE ===============================================================

    def _queue(self, step: TD_State, cmd: Command, runlist: str = "", dependsOn: str = "", always: bool = False, prepare=None,
               deadlineMs: int | None = None, affects: str = "", then=None) -> str:
        cmd.expected_ms = cmd.expected_ms or self.EXPECTED_MS.get(step, 0)
        with Job.lock:          # kept: the registry may forget it once it is finished, the drive takes it over later
            entry: str = Job.Add(cmd, tape=self.id, dependsOn=dependsOn, runlist=runlist, always=always, prepare=prepare,
                                 deadlineMs=self.DEADLINE_MS.get(step) if deadlineMs is None else deadlineMs,
                                 action=step.name, affects=affects or self.id, then=then)
            self.entries.append((step, Job.Get(entry)))
        self.command = cmd
        log.log(logging.INFO if step in {TD_State.REWIND, TD_State.EJECT, TD_State.LOAD} else logging.DEBUG,
                LogEntry(step.name, self.id, state="QUEUED"))
        return entry

    def refresh(self) -> None:
        """
        Takes over what its finished steps did to the tape. The state is what the queue holds for the drive, whoever
        queued it (a chip read too): the same that `Job.Occupied()` sees, so a drive with orders never says IDLE.
        """
        before: TD_State = self._state
        self._takeOverSteps()
        orders: List[Entry] = Job.Orders(self.id)
        running: Entry | None = next((e for e in orders if e.state is EntryState.RUNNING), None)
        if running is not None:
            self._state = self.WORKING.get(running.action, TD_State.QUEUED)
            if self._state in {TD_State.WRITE, TD_State.READ}:
                self._tape.moved()
        elif orders:
            self._state = TD_State.QUEUED
        else:
            self._state = self._failed or TD_State.IDLE
            if self._gather:
                self.refreshTape()
                self._tape.loaded()
        if self._state is not before:
            log.debug(LogEntry("DRIVE", self.id, change=(before.name, self._state.name)))

    def _takeOverSteps(self) -> None:
        """
        Its finished steps, each once and in order, from the entries it keeps: the registry may have forgotten them
        (the heartbeat clears what it asked, a new job list what the last one did). A step that was flushed unfinished
        never ends and is dropped. A step that never ran (its job failed or was ended before) or was ended on request
        says nothing about the drive: the journal of the job has it.
        """
        with Job.lock:          # the heartbeat and a request may look at once: each step is taken over by one of them
            done: int = 0
            for step, entry in self.entries:
                if Job.Flushed(entry):
                    done += 1
                    continue
                if entry.state not in Job.FINISHED:
                    break           # it waits or runs, and the steps behind it run after it
                done += 1
                if entry.state is EntryState.COMPLETED:
                    self._failed, self._why = None, ""
                    self._takeOver(step)
                    continue
                if entry.ended or not entry.command.didRun:
                    if entry.command.didRun:
                        self._tape.moved()      # ended on request: where the tape stands is not known
                    continue
                self._failed = self._failure(step, entry.command.exitCode)
                said: List[str] = entry.command.errorLines() or entry.command.status_msg
                self._why = step.name + " failed: " + (said[-1].strip() if said else "exit code " + str(entry.command.exitCode))
                log.error(LogEntry(step.name, self.id, state="FAILED", exit_code=entry.command.exitCode,
                                   details=(self._failed.name, *entry.command.status_msg),
                                   stderr=entry.command.errorLines()[-1].strip() if entry.command.errorLines() else ""))
                if self._failed is TD_State.NO_TAPE:
                    self._tape = Tape()
            del self.entries[:done]

    @staticmethod
    def _failure(step: TD_State, exitCode: int) -> TD_State:
        if step in {TD_State.REWIND, TD_State.EJECT, TD_State.LOAD}:
            return TapeDrive.FAILURES.get(exitCode, TD_State.ERROR)
        return TD_State.ERROR       # a dd that happens to end with the same number is an ordinary error

    def _takeOver(self, step: TD_State) -> None:
        "What a finished step did to the tape: the tape knows, the drive only tells it which step it was."
        match step:
            case TD_State.REWIND:
                self._tape.rewound()
                log.debug(LogEntry("REWIND", self.id, state="COMPLETED"))
            case TD_State.LOAD:
                log.info(LogEntry("LOAD", self.id, state="COMPLETED"))
                self._gather = True     # now the drive can tell what tape it is: type, write protect, chip (`refresh()` asks)
                self._tape.loaded()
            case TD_State.WRITE | TD_State.READ:
                self._tape.moved()
            case TD_State.EJECT:
                log.info(LogEntry("EJECT", self.id, state="COMPLETED"))
                self._tape = Tape()
                self._tape.state = E_Tape.UNLOADED      # the cartridge stays in the drive until it is taken out

    # === ASKING THE DRIVE ====================================================
    # Nothing here moves the tape, so it does not wait in the queue of the drive: an urgent call of Job, with a deadline.
    # A hung drive can not hang the caller: after ASK_TIMEOUT the call is given up (its thread ends when the drive answers).

    def _ask(self, question, report: bool = True):
        """
        The answer of `question(path)` as an urgent call with ASK_TIMEOUT, None if it failed. Never while the drive has
        orders: a question between two `dd` makes the next one fail with EBUSY.
        """
        if Job.Occupied(self.id):
            return None
        call: CallCommand = Job.Run(CallCommand(question, self.path), int(self.ASK_TIMEOUT * 1000))     # type: ignore
        if call.exitCode == 0:
            return call.result
        if report:
            self.error = " ".join(call.stderr) or "no answer within " + str(self.ASK_TIMEOUT) + " s"
            if self.error != self._warned:      # the heartbeat asks again and again, the log hears it once
                self._warned = self.error
                log.warning(LogEntry("ASK", self.id, state="FAILED", details=(self.error,)))
        return None

    def refreshDrive(self) -> None:
        """Vendor, model and serial. The drive works without them."""
        self.vendor = self.sysfsRead(self.path, "vendor") or self.vendor
        self.model = self.sysfsRead(self.path, "model") or self.model
        self.serial = self._ask(TD_Ioctl.serial) or self.serial
        self.reservation = self._ask(TD_Ioctl.reservation, report=False) or self.reservation

    def poll(self) -> None:
        """
        The heartbeat of an idle drive: serial, reservation (taken again), tape. A released drive is not asked: the
        operator works with it (`dd` by hand), and `st` allows one open at a time.
        """
        self.refresh()
        if self._released or Job.Occupied(self.id):
            return
        self.error = ""
        if not self.serial:
            self.refreshDrive()
        reservation: dict | None = self._ask(TD_Ioctl.reservation, report=False)
        if reservation is not None:
            self.reservation = reservation
            if reservation and not reservation.get("holder") and not self._released:
                self.reserve()
        self.refreshTape(reread=False)
        if not self.error:
            self._warned = ""

    def refreshTape(self, reread: bool = True) -> None:
        """
        What tape is in the drive (MTIOCGET), and the chip read queued. `reread=False` keeps a tape that looks the same.
        """
        if self._tape.override or Job.Occupied(self.id):
            return
        self._gather = False
        status: dict | None = self._ask(TD_Ioctl.status)
        if status is None:              # keep what is known
            if self._tape.state is E_Tape.NO_TAPE:
                self._tape.state = E_Tape.UNKNOWN
            return
        # The sense tells more, if the drive has one: a drive that says nothing is not ready, and that is all we know
        sense: int = 0 if status["noTape"] or status["online"] else TD_Ioctl.explain(self._ask(TD_Ioctl.ready, report=False) or {})
        known: E_Tape = self._tape.state
        found: Tape = Tape.of(status, sense)
        if not reread and (found.state, found.type.type, found.write_protect) == (self._tape.state, self._tape.type.type, self._tape.write_protect):
            return
        self._tape = found
        self._failed, self._why = None, ""      # what the last step found belongs to the tape it found it with
        if self._tape.state is not known:
            log.log(logging.DEBUG if known is E_Tape.UNKNOWN else logging.INFO,
                    LogEntry("CHANGE", self.id, change=(known.name, self._tape.state.name)))
        self._tape.cartridgeMemory = CartridgeMemory(self.path, self.id)
        if self._tape.state in {E_Tape.ONLINE, E_Tape.WRITE_PROTECT}:
            self._tape.cartridgeMemory.read()       # a step of the queue: the tape is described when the drive gets to it

    def recheck(self) -> None:
        "A job found another tape than described: once the drive is idle it is asked again (type, write protect, chip)"
        self._gather = True

    def reserve(self) -> bool:
        "The drive is ours alone (`TD_Ioctl.reserve`): nobody on another path or host can use it until `release()`. False and `error` if it did not work."
        self._released = False
        return self._reservation(TD_Ioctl.reserve)

    def release(self) -> bool:
        "Gives the drive back, only the operator does that (REST). A reservation of somebody else stays."
        self._released = True
        return self._reservation(TD_Ioctl.release)

    @property
    def released(self) -> bool:
        "The operator gave the drive back: the heartbeat neither reserves it again nor reads the TOC of its tape."
        return self._released

    def _reservation(self, operation) -> bool:
        @wraps(operation)       # the call keeps the name of the operation
        def call(path: str) -> bool:
            return operation(path) or True

        done: bool = self._ask(call) is True
        self.reservation = self._ask(TD_Ioctl.reservation, report=False) or self.reservation
        log.log(logging.INFO if done else logging.WARNING, LogEntry(
            operation.__name__.upper(), self.id, state="COMPLETED" if done else "REFUSED", details=() if done else (self.error,)))
        return done

    def requireTape(self) -> None:
        """Before a job: is there a tape? ValueError if not, or if the drive is not ready. `UNKNOWN` is no reason to refuse."""
        self.refresh()
        self.refreshTape()              # a tape may have been inserted since
        if self._tape.refusal():
            log.warning(LogEntry("JOB", self.id, state="REFUSED", details=(self._tape.refusal(),)))
            raise ValueError(self._tape.refusal())

    def tapeOverride(self, tape: Tape) -> None:
        "The operator says what is in the drive, it is not asked again until the tape is ejected."
        tape.override = True
        self._tape = tape
        log.info(LogEntry("OVERRIDE", self.id, state=tape.state.name, details=("the operator says what tape it is",)))

    # === SYSTEM ==============================================================

    def _asdict(self) -> dict:
        data = {
            "environment": {
                "path": self.path,
                "generic_path": self.generic_path,
                "wwid": self.wwid,
                "paths": [{"path": p, "generic_path": g} for p, g in self.paths]},
            "drive_info": {
                "vendor": self.vendor,
                "model": self.model,
                "serial": self.serial },
            "state": self.state.name,
            "error": self.error or (self._why if self._state is self._failed else ""),
            "blocksize": self.blocksize,
            "reservation": self.reservation,
            "tape": self.tape._asdict(),
            "command" : None if self.command is None else self.command._asdict()
        }

        return data

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)
