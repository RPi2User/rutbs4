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
from backend.Job import EntryState, Job
from backend.Log import Log, LogEntry

from backend.TD_Ioctl import TD_Ioctl
from backend.CartridgeMemory import CartridgeMemory
from backend.Tape import Tape, E_Tape

log = Log.get("TAPE")

class TD_State(Enum):
    IDLE = 0        # Desired State
    QUEUED = 1      # orders wait in the Job queue
    REWIND = 2 
    EJECT = 3
    WRITE = 4
    READ = 5
    LOAD = 6        # a cartridge is loaded
    ERROR = -1      # the last finished order failed
    NO_TAPE = -2    # the last rewind / eject found no tape
    BUSY = -3       # the last rewind / eject found the device opened by somebody else
    NOT_READY = -4  # the last rewind found the drive loading or unloading a tape
    UNLOADED = -5   # the last rewind found a cartridge in the drive that is not loaded
    RESERVED = -6   # the last order was refused: somebody else holds the reservation of the drive

class TapeDrive:

    """
    ### === TapeDrive ====================================================

    A tape drive does a few things, each one a step in the Job queue (returns the entry id, pass it
    as `dependsOn` to the next step; every step takes `runlist`, `dependsOn`, `always`, `prepare` and `then`, see Job):

    | `TapeDrive.`                  | What                                                            |
    |-------------------------------|-----------------------------------------------------------------|
    | `Rewind()`                    | `TD_Ioctl.rewind(<nst>)`, also the question whether the drive can take an order |
    | `Eject()`                     | `TD_Ioctl.eject(<nst>)`. Never part of a test.                  |
    | `Load()`                      | `TD_Ioctl.load(<nst>)`: a cartridge that is in the drive, but not loaded |
    | `Write(source)`               | `dd if=<source> of=<nst>`: one tape file                        |
    | `Read(target)`                | `dd if=<nst> of=<target>`: the next tape file                   |
    | `WriteRandom(size, blocksize)` | incompressible test data to the tape, for the block size benchmark |

    **The OS only has to give:** the list of the nst devices, rewind, eject, `dd if=` and `dd of=`. There is no `mt`, no sg3_utils
    and no /dev/sgX (`generic_path` is information). Everything else is optional, and must never stop a job:

    - vendor, model: /sys/class/scsi_tape/nstX/device/{vendor,model}, read by the kernel when it found the drive
    - serial: INQUIRY, VPD page 0x80 (unit serial number), through SG_IO (`TD_Ioctl.serial()`)
    - the tape (`self.tape`): MTIOCGET and the sense of TEST UNIT READY, see `refreshTape()`. Its `TapeType` is the SCSI density code
      of the medium (`TapeType.detect()`), which is standardized; the medium type of MODE SENSE is not. If the drive does not tell,
      the tape is `UNKNOWN` and the operator may describe it with `tapeOverride()` (the software assumes write-protect is off).
    - wwid: some tape drives show up as several scsi devices: my LTO8 is recognized either as /dev/st0 AND /dev/st1. The kernel
      reads the id of the logical unit (INQUIRY VPD page 0x83) and publishes it as wwid, see TD_Pool. An old drive (SCSI level SPC)
      may have none, e.g. the IBM ULTRIUM-TD3.

    The state of the tape is kept in software (`Tape.rewound()`, `loaded()`, `moved()`): a drive tells little, and only a rewind puts
    the tape at its begin.

    **Never read at the end of the data.** The kernel driver (`st`) latches that and answers every
    later read with an I/O error until it is repositioned through the driver itself, as `Rewind()` does (a rewind with
    `sg_raw` does not help). `dd` opens the device blocking: without a tape it waits 2 minutes, so a
    job rewinds first. `dd` must also not use
    `iflag=fullblock` on the tape: after a short last block it swallows the file mark and goes on
    reading the next tape file. `Read()` therefore stops at the file mark by itself. Writing needs
    `conv=nocreat`: if the drive is gone `dd` would make a regular file `/dev/nstX` and fill the memory with it.

    Vendor, model, serial and the tape are asked when it is created, not in the queue (`_ask`: an urgent call of `Job`). `state`
    is derived from the Job entries of the drive: `IDLE`, `QUEUED`, the running step (`REWIND`, `EJECT`, `LOAD`, `WRITE`, `READ`),
    or if the last finished step failed `ERROR`, `NO_TAPE`, `BUSY`, `NOT_READY` (it loads or unloads) or `UNLOADED` (the cartridge is in, but not loaded).

    The two paths of a drive with two cables are in `paths`, the first one is used (see TD_Pool).
    `id` is the key the Job uses, one step at a time runs per id.

    Without hardware only the tests go (`FakeTapeDrive` in `tests/fixtures.py`): a regular file as device, rewind and eject
    are commands, nobody is asked.

    Sources: (ISO/IEC 14776-453) https://www.t10.org/ftp/t10/document.08/08-309r1.pdf, st(4), linux/mtio.h, linux/sg.h
    """

    SYSFS: str = "/sys/class/scsi_tape"
    ASK_TIMEOUT: float = 2          # seconds to wait for the drive when it is asked something, a hung one must not hang us
    TOC_BLOCK: str = "64K"          # a TOC is always written and read in blocks of this size: it is read before its header, which holds the
                                    # block size of the files, is known. The drive hands out each block as it was written: a buffer
                                    # smaller than the block fails, bigger than the limit of the HBA fails (aic79xx: 4M works, 8M is EBUSY)
    EXPECTED_MS: dict = {TD_State.REWIND: 90_000, TD_State.EJECT: 20_000, TD_State.LOAD: 15_000}     # for the progress, measured on LTO-3 and LTO-8
    DEADLINE_MS: dict = {TD_State.REWIND: 600_000, TD_State.EJECT: 600_000, TD_State.LOAD: 300_000}   # a hung drive does not hold the queue for ever
    FAILURES: dict = {TD_Ioctl.NO_MEDIUM: TD_State.NO_TAPE, TD_Ioctl.BUSY: TD_State.BUSY,
                      TD_Ioctl.NOT_READY: TD_State.NOT_READY, TD_Ioctl.UNLOADED: TD_State.UNLOADED,
                      TD_Ioctl.RESERVED: TD_State.RESERVED}    # exit code of a rewind, eject or load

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
        self.entries: List[Tuple[TD_State, str]] = []   # (step, Job entry id), in the order added
        self._taken: set = set()                        # entries whose result is already taken over
        self._state: TD_State = TD_State.IDLE
        self._gather: bool = False                      # a load finished while orders were waiting: ask what tape it is when the drive is idle
        self.refreshDrive()
        if reserve:             # before the tape is asked: that queues the reading of the chip, and a drive with an order is not asked
            self.reserve()
        self.refreshTape()
        log.debug(LogEntry("FOUND", self.id, details=(f"{self.vendor} {self.model}, serial {self.serial}, path {self.path}, "
                                                      f"{len(self.paths)} path(s)",)))

    @property
    def id(self) -> str:
        """
        Identifies the drive, no matter which of its paths is used. Job allows one command per id.
        A drive that was listed twice (no wwid) has two ids: whether it can take an order is
        for the drive itself to say, see DESIGN.md.
        """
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
        One tape file: the content of `source`, in blocks of `blocksize` (default: that of the drive).
        Without `source` the content is the standard input of the step, which the caller gives with `Command.feed()` in the
        `prepare` hook (a TOC is sealed right before it is written).
        `through` encrypts on the way: `openssl ... < source | dd of=<drive>`, no encrypted copy is made. A pipe: if
        either program fails the step fails (pipefail). `size` is that of `source`, it serves the progress display.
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
        The next tape file, from the current position, into `target`. Ends at its file mark.
        Without `target` the content is the output of the step, `TapeDrive.Text()` takes it (a TOC is small).
        `count` > 0 stops after that many blocks, for a tape file that may be something else than expected.
        `blocksize` is the one it was written with (the header of the TOC), the TOC itself needs none.
        `through` decrypts on the way: `dd if=<drive> | openssl ... -d > target`, no encrypted copy is made, see `Write()`.
        `checksum` is the program that makes the checksum of its standard input (`Checksum.program()`): the decrypted bytes
        go to `target` and to it in one pipe (`... | tee target | openssl sha256 -r`), the output of the step is its line.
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
        entry: str = Job.Add(cmd, tape=self.id, dependsOn=dependsOn, runlist=runlist, always=always, prepare=prepare,
                             deadlineMs=self.DEADLINE_MS.get(step) if deadlineMs is None else deadlineMs,
                             action=step.name, affects=affects or self.id, then=then)
        self.entries.append((step, entry))
        self.command = cmd
        log.log(logging.INFO if step in {TD_State.REWIND, TD_State.EJECT, TD_State.LOAD} else logging.DEBUG,
                LogEntry(step.name, self.id, state="QUEUED"))
        return entry

    def refresh(self) -> None:
        """Derives the state from the Job entries and takes over what a finished step changed on the tape."""
        if not self.entries:
            return

        before: TD_State = self._state
        active: TD_State | None = None
        queued: bool = False
        failure: TD_State | None = None

        for step, entryId in list(self.entries):
            try:
                entry = Job.Get(entryId)
            except LookupError:
                self.entries.remove((step, entryId))    # its job list was replaced
                self._taken.discard(entryId)
                continue

            if entry.state is EntryState.COMPLETED:
                failure = None
                if entryId not in self._taken:
                    self._taken.add(entryId)
                    self._takeOver(step)
            elif entry.state in {EntryState.FAILED, EntryState.KILLED}:
                failure = self._failure(step, entry.command.exitCode)
                if entryId not in self._taken:
                    self._taken.add(entryId)
                    log.error(LogEntry(step.name, self.id, state="FAILED", exit_code=entry.command.exitCode,
                                       details=(failure.name, *entry.command.status_msg),
                                       stderr=entry.command.errorLines()[-1].strip() if entry.command.errorLines() else ""))
                    if failure is TD_State.NO_TAPE:
                        self._tape = Tape()
            elif entry.state is EntryState.RUNNING:
                active = step
                if step in {TD_State.WRITE, TD_State.READ}:
                    self._tape.moved()
            else:
                queued = True

        if active:
            self._state = active
        elif queued:
            self._state = TD_State.QUEUED
        else:
            self._state = failure or TD_State.IDLE
            if self._gather:
                self.refreshTape()
                self._tape.loaded()
        if self._state is not before:
            log.debug(LogEntry("DRIVE", self.id, change=(before.name, self._state.name)))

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

    # === ASKING THE DRIVE ====================================================
    # Nothing here moves the tape, so it does not wait in the queue of the drive: an urgent call of Job, with a deadline.
    # A hung drive can not hang the caller: after ASK_TIMEOUT the call is given up (its thread ends when the drive answers).

    def _ask(self, question, report: bool = True):
        """
        The answer of `question(path)`, None if it failed or took too long (and, with `report`, the reason in `error`).
        Not while an order waits or runs on the drive: the `st` driver allows one open at a time, a question between two `dd`
        of a job would make the next one fail with EBUSY. What is known stays; `refresh()` asks again when the drive is idle.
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
        The heartbeat: asks an idle drive what changed. A drive nobody holds is reserved again (a power cycle drops the
        reservation) unless the operator released it, and the chip is only read if another tape is found. A drive with
        orders is left alone.
        """
        self.refresh()
        if Job.Occupied(self.id):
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
        What tape is in the drive (MTIOCGET). `UNKNOWN` if the drive does not tell (it is busy, or it is no real
        drive), `NO_TAPE` if the driver says so. An unknown density is a tape of an unknown LTO version.
        With `reread=False` a tape that looks like the one that was there (state, type, write protect) stays as it is
        known, position and chip included. A tape changed between two looks that looks the same is not noticed.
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
        if self._tape.state is not known:
            log.log(logging.DEBUG if known is E_Tape.UNKNOWN else logging.INFO,
                    LogEntry("CHANGE", self.id, change=(known.name, self._tape.state.name)))
        self._tape.cartridgeMemory = CartridgeMemory(self.path, self.id)
        if self._tape.state in {E_Tape.ONLINE, E_Tape.WRITE_PROTECT}:
            self._tape.cartridgeMemory.read()       # a step of the queue: the tape is described when the drive gets to it

    def reserve(self) -> bool:
        "The drive is ours alone (`TD_Ioctl.reserve`): nobody on another path or host can use it until `release()`. False and `error` if it did not work."
        self._released = False
        return self._reservation(TD_Ioctl.reserve)

    def release(self) -> bool:
        "Gives the drive back, only the operator does that (REST). A reservation of somebody else stays."
        self._released = True
        return self._reservation(TD_Ioctl.release)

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
            "error": self.error,
            "blocksize": self.blocksize,
            "reservation": self.reservation,
            "tape": self.tape._asdict(),
            "command" : None if self.command is None else self.command._asdict()
        }

        return data

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)
