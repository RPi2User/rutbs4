import atexit
from enum import Enum
import json
import logging
import os
import signal
import sys
import threading
import time
import traceback
import uuid
from typing import Callable, Dict, List, Optional

from backend.CallCommand import CallCommand
from backend.Command import Command
from backend.ErrorArchive import ErrorArchive
from backend.Log import JobRef, Log, LogEntry

log = Log.get("JOB")

class EntryState(Enum):
    KILLED = -2     # deadline exceeded, the process was killed (or given up)
    FAILED = -1
    WAITING_FOR_PARENT = 0
    READY4EXEC = 1
    RUNNING = 2
    COMPLETED = 3

class JobBusy(RuntimeError):
    "a new job list for a caller whose job is still running (REST: 409)"

class JobStop(RuntimeError):
    "raised by a `prepare` hook that ends its job on purpose (a check found it must not go on): no failure, a WARNING"

class Entry():

    """One Command in the queue and how it is scheduled, see `Job.Add()`."""

    def __init__(self, command: Command, tape: str = "", dependsOn: str = "", runlist: str = "", always: bool = False,
                 prepare: Callable[[], None] | None = None, waitFor: List[str] | None = None,
                 startAfterCreate: bool = False, deadlineMs: int = 0, drive: str = "", action: str = "", affects: str = "",
                 then: Callable[[], None] | None = None) -> None:
        self.then: Callable[[], None] | None = then
        self.id: str = str(uuid.uuid4())
        if not action:
            action, described = command.describe()
            affects = affects or described
        self.action: str = action                       # what the journal says, see `Job.journal`
        self.affects: str = affects
        self.prepare: Callable[[], None] | None = prepare
        self.error: str = ""
        self.ended: bool = False                # on purpose (`Job.Cancel()`, `JobStop`): no failure of the drive, its END a WARNING
        self.command: Command = command
        self.tape: str = tape
        self.drive: str = drive or tape
        self.caller: str = ""                   # set by Job.Add()
        self.dependsOn: str = dependsOn
        self.waitFor: List[str] = list(waitFor or [])
        self.runlist: str = runlist
        self.always: bool = always
        self.state: EntryState = EntryState.WAITING_FOR_PARENT if dependsOn or self.waitFor else EntryState.READY4EXEC
        self.urgent: bool = startAfterCreate
        self.deadlineMs: int = deadlineMs
        self.deadline: float = 0.0              # time.monotonic() of the kill, urgent only

        if startAfterCreate:                    # LAST step: everything else is set when the process runs
            self.command.start()
            self.deadline = time.monotonic() + deadlineMs / 1000
            self.state = EntryState.RUNNING

    @property
    def parents(self) -> List[str]:
        return ([self.dependsOn] if self.dependsOn else []) + self.waitFor

    def _asdict(self) -> dict:
        _out: dict = {
            "id": self.id,
            "action": self.action,
            "affects": self.affects,
            "state": self.state.name,
            "tape": self.tape,
            "drive": self.drive,
            "caller": self.caller,
            "depends_on": self.dependsOn,
            "wait_for": self.waitFor,
            "runlist": self.runlist,
            "always": self.always,
            "urgent": self.urgent,
            "deadline_ms": self.deadlineMs,
            "error": self.error,
            "command": self.command._asdict(),
        }
        return _out

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)

class JobState(Enum):
    EMPTY = -1
    IDLE = 0
    WORKING = 1

class Job():

    """
    The batch system of the host, the only place that starts a Command: one queue for the thread limit, one entry at a
    time per drive in the order of `Add()`, runlists, callers, urgent entries with deadlines. See docs/backend/Job.md.
    """

    DEFAULT_THREADLIMIT: int = os.cpu_count() or 1
    FINISHED = {EntryState.COMPLETED, EntryState.FAILED, EntryState.KILLED}
    DEFAULT_DEADLINE_MS: int = 2000             # urgent Entries; `find` of a folder gets 60 s from its caller
    URGENT_KEEP: int = 200                      # finished urgent Entries that stay in the registry

    state: JobState = JobState.EMPTY
    queue: List[Entry] = []
    urgent: List[Entry] = []                    # started by Add(urgent=True), never part of the queue
    index: Dict[str, Entry] = {}                # both lists by id: a folder has thousands of Entries, nothing may search them
    commands: set = set()                       # id() of every Command in both lists
    host: str = "host"                          # the caller of the batch jobs of the host, Host sets it to its fingerprint
    lists: Dict[str, str] = {}                  # runlist -> caller, see NewList()
    errors: ErrorArchive = ErrorArchive()
    reported: set = set()                       # runlist (or id of an Entry without) that is in the archive
    aborted: set = set()                        # runlists with a FAILED Entry, as of the last _updateStates()
    limit: int = DEFAULT_THREADLIMIT            # max. parallel CPU/Disk Entries
    lock: threading.RLock = threading.RLock()   # Add() and the scheduler thread share the queue
    scheduler: Optional["JobScheduler"] = None

# --- PUBLIC FUNCTIONS ----------------------------------------------------------------------------

    @staticmethod
    def Add(cmd: Command, tape: str = "", dependsOn: str = "", runlist: str = "", always: bool = False,
            prepare: Callable[[], None] | None = None, waitFor: List[str] | None = None,
            urgent: bool = False, deadlineMs: int | None = None, drive: str = "", action: str = "", affects: str = "",
            then: Callable[[], None] | None = None) -> str:
        with Job.lock:
            if id(cmd) in Job.commands:
                raise ValueError("ERROR: Command already queued, create a new Command object")

            if urgent:
                if tape or dependsOn or runlist or always or prepare or waitFor or then:
                    raise ValueError("ERROR: An urgent Entry stands alone: no tape, parent, runlist, prepare or then")
                _u: Entry = Entry(cmd, startAfterCreate=True, deadlineMs=Job.DEFAULT_DEADLINE_MS if deadlineMs is None else deadlineMs,
                                  drive=drive, action=action, affects=affects)     # starts the Command
                _u.caller = Job.PollCaller()
                Job.urgent.append(_u)
                Job._register(_u)
                Job._trimUrgent()
                Job.journal(_u, "START")
                return _u.id

            for parent in ([dependsOn] if dependsOn else []) + list(waitFor or []):
                Job.Get(parent)         # raises LookupError if the parent is unknown

            _e: Entry = Entry(cmd, tape, dependsOn, runlist, always, prepare, waitFor, deadlineMs=deadlineMs or 0, drive=drive, action=action,
                              affects=affects, then=then)
            _e.caller = Job.lists.get(runlist, "") if runlist else Job.PollCaller()
            Job.queue.append(_e)
            Job._register(_e)
            log.debug(LogEntry(_e.action, _e.affects, event="QUEUE", job=Job._ref(_e),
                               details=(f"runlist {runlist or '-'}, after {', '.join(_e.parents) or '-'}",)))
            Job._updateState(_e)        # parent might already be COMPLETED
            if _e.runlist in Job.aborted and not _e.always:
                _e.state = EntryState.FAILED
            if Job.state is JobState.EMPTY:
                Job._setState(JobState.IDLE)
            return _e.id

    @staticmethod
    def Run(cmd: Command, deadlineMs: int = DEFAULT_DEADLINE_MS) -> Command:
        """An urgent Entry and the wait for it; returns the finished Command. Safe inside `prepare` hooks."""
        with Job.lock:          # the Entry itself is kept: the heartbeat may remove it from the registry once it is finished
            entry: Entry = Job.Get(Job.Add(cmd, urgent=True, deadlineMs=deadlineMs))
        while entry.state not in Job.FINISHED:
            time.sleep(0.002)
            with Job.lock:
                Job._checkUrgent(entry)
        return cmd

    @staticmethod
    def PollCaller() -> str:
        "The caller of what the host asks on its own"
        return Job.host + "/poll"

    @staticmethod
    def DriveCaller(drive: str) -> str:
        "The caller of the look at the TOC of the tape in one drive: its fingerprint is not known yet, the other drives look as well"
        return Job.host + "/" + drive

    @staticmethod
    def NewList(caller: str, runlist: str = "") -> str:
        """
        The next job list of `caller`: removes the finished Entries of its last one and returns the runlist id.
        JobBusy while an Entry of the caller is unfinished. Hold `Job.lock` from here until the Entries are added.
        """
        if not caller:
            raise ValueError("A job list needs a caller, a tape job the fingerprint of its tape")
        with Job.lock:
            Job._updateStates()
            if any(e.caller == caller and e.state not in Job.FINISHED for e in Job.queue):
                raise JobBusy("The job of " + caller + " is still running")
            Job.Recycle(caller)
            runlist = runlist or str(uuid.uuid4())
            Job.lists[runlist] = caller
            return runlist

    @staticmethod
    def Recycle(caller: str) -> None:
        "Removes the finished Entries of a caller. What failed is in the archive before."
        with Job.lock:
            for entry in Job.urgent:
                Job._checkUrgent(entry)
            Job._archiveFailed()
            Job._drop([e for e in Job.queue + Job.urgent if e.caller == caller])

    @staticmethod
    def Summary() -> List[dict]:
        "Per caller: `caller`, `state` (RUNNING, else FAILED, else COMPLETED) and how many `entries`"
        with Job.lock:
            return [{"caller": c, "state": Job._stateOf(es), "entries": len(es)} for c, es in Job._byCaller().items()]

    @staticmethod
    def Lists() -> List[dict]:
        "The registry by caller: `caller`, `state` and the `entries`"
        with Job.lock:
            return [{"caller": c, "state": Job._stateOf(es), "entries": [e._asdict() for e in es]} for c, es in Job._byCaller().items()]

    @staticmethod
    def Errors() -> List[dict]:
        with Job.lock:
            for entry in Job.urgent:
                Job._checkUrgent(entry)
            Job._archiveFailed()
            return Job.errors.list()

    @staticmethod
    def Forget(errorId: str = "") -> int:
        "Deletes one error of the archive, or all of them; returns how many"
        with Job.lock:
            return int(Job.errors.delete(errorId)) if errorId else Job.errors.clear()

    @staticmethod
    def Occupied(tape: str) -> bool:
        "True if an Entry of this drive is waiting or running. Whoever asks the drive then, makes the next `dd` fail with EBUSY (one open at a time)."
        with Job.lock:
            return any(e.tape == tape and e.state not in Job.FINISHED for e in Job.queue)

    @staticmethod
    def Orders(tape: str) -> List[Entry]:
        "The Entries of this drive that wait or run, in queue order, whoever queued them: what `Occupied()` sees."
        with Job.lock:
            return [e for e in Job.queue if e.tape == tape and e.state not in Job.FINISHED]

    @staticmethod
    def Flushed(entry: Entry) -> bool:
        "True if a kept Entry left the registry unfinished: it was flushed and never ends. A finished one may leave."
        with Job.lock:
            return entry.state not in Job.FINISHED and Job.index.get(entry.id) is not entry

    @staticmethod
    def Failed(runlist: str) -> bool:
        """True if an Entry of the runlist failed. Closing steps (always=True) do not count."""
        with Job.lock:
            return any(e.runlist == runlist and e.state is EntryState.FAILED and not e.always for e in Job.queue)

    @staticmethod
    def Get(entryId: str) -> Entry:
        with Job.lock:
            entry: Entry | None = Job.index.get(entryId)
            if entry is not None:
                if entry.urgent:
                    Job._checkUrgent(entry)     # whoever looks drives the deadline
                return entry
        raise LookupError("Entry not found: " + entryId)

    @staticmethod
    def Registry(drive: str = "") -> dict:
        """All Entries as dict; with `drive` only those of that drive."""
        with Job.lock:
            return {entry.id: entry._asdict() for entry in Job.queue + Job.urgent if not drive or entry.drive == drive}

    @staticmethod
    def _asdict() -> dict:
        "The whole queue: state, thread limit, scheduler and every Entry"
        with Job.lock:
            return {
                "state": Job.state.name,
                "limit": Job.limit,
                "scheduler": None if Job.scheduler is None else Job.scheduler._asdict(),
                "entries": Job.Registry(),
            }

    @staticmethod
    def Flush(killRunning: bool = True, drive: str = "") -> None:
        """Kills and removes the Entries (of one drive), or with killRunning=False removes the finished ones."""
        with Job.lock:
            mine = lambda e: not drive or e.drive == drive
            if killRunning:
                killed: int = 0
                for entry in Job.queue + Job.urgent:
                    if mine(entry) and entry.state is EntryState.RUNNING:
                        entry.command.status()
                        if entry.command.running:      # it may have ended and nobody looked since
                            entry.command.kill()
                            killed += 1
                if killed:
                    log.warning(LogEntry("FLUSH", drive, details=(f"{killed} running entries killed",)))
                Job._remove({e.id for e in Job.queue + Job.urgent if mine(e)})
            else:
                Job._updateStates()
                Job._drop([e for e in Job.queue + Job.urgent if mine(e)])

    @staticmethod
    def Cancel(entries: List[Entry], keep: List[str] | None = None, why: str = "cancelled on request") -> None:
        """
        Ends the entries of a job on request: what waits never runs, what runs is asked to end and killed if it does
        not. A call (rewind, eject, the chip) cannot be interrupted, it ends by itself. The closing steps in `keep` still
        run; one that was flushed unfinished cannot, it ends here like every other one.
        """
        with Job.lock:
            kept: set = set(keep or [])
            ended: int = 0
            for e in entries:
                flushed: bool = Job.Flushed(e)
                if e.state in Job.FINISHED or (e.id in kept and not flushed):
                    continue
                if e.state is EntryState.RUNNING and not flushed:
                    if isinstance(e.command, CallCommand):
                        continue            # it cannot be interrupted, it is waited for
                    e.command.kill()        # its end is taken over with the next tick: FAILED, it did not finish
                    ended += 1
                else:
                    e.state = EntryState.FAILED
                e.ended = True
                e.error = why
            log.warning(LogEntry("CANCEL", entries[0].runlist if entries else "", details=(why, f"{ended} running entries ended, {len(kept)} closing steps kept")))
            Job._updateStates()

    @staticmethod
    def Refresh() -> None:
        with Job.lock:
            for entry in Job.urgent:
                Job._checkUrgent(entry)
            Job._updateStates()
            Job._startEntries()
            Job._updateJobState()
            Job._archiveFailed()

    @staticmethod
    def Wait(entryIds: List[str], timeoutSec: float = 0) -> bool:
        """Blocks until the Entries are finished, ticking by itself; timeoutSec 0 waits for ever. False on timeout."""
        end: float = time.time() + timeoutSec
        with Job.lock:          # kept: a finished Entry may leave the registry meanwhile
            entries: List[Entry] = [Job.Get(i) for i in entryIds]
        while any(e.state not in Job.FINISHED for e in entries):
            if timeoutSec and time.time() > end:
                return False
            Job.Refresh()
            time.sleep(0.01)
        return True

    @staticmethod
    def Work(delayMs: int = 500) -> None:
        if Job.scheduler is None or not Job.scheduler.is_alive():
            Job.scheduler = JobScheduler(delayMs)
            Job.scheduler.start()

    @staticmethod
    def Stop() -> None:
        if Job.scheduler is not None:
            Job.scheduler.running = False
            Job.scheduler.join()
            Job.scheduler = None

    @staticmethod
    def KillAtExit() -> None:
        """For command line programs: exit, SIGTERM and SIGHUP end the Commands they started."""
        atexit.register(Job.Flush)
        for number in (signal.SIGHUP, signal.SIGTERM):
            if signal.getsignal(number) is signal.SIG_DFL:
                signal.signal(number, lambda n, _frame: sys.exit(128 + n))

# --- PRIVATE FUNCTIONS ---------------------------------------------------------------------------

    @staticmethod
    def _register(e: Entry) -> None:
        Job.index[e.id] = e
        Job.commands.add(id(e.command))

    @staticmethod
    def _drop(entries: List[Entry]) -> None:
        "Removes those that are finished and that no Entry still waits for"
        needed: set = {p for e in Job.queue if e.state is EntryState.WAITING_FOR_PARENT for p in e.parents}
        Job._remove({e.id for e in entries if e.state in Job.FINISHED and e.id not in needed})

    @staticmethod
    def _remove(ids: set) -> None:
        gone: set = {e.runlist for e in Job.queue if e.id in ids and e.runlist}
        Job.queue[:] = [e for e in Job.queue if e.id not in ids]
        Job.urgent[:] = [e for e in Job.urgent if e.id not in ids]
        Job.index = {e.id: e for e in Job.queue + Job.urgent}
        Job.commands = {id(e.command) for e in Job.queue + Job.urgent}
        for runlist in gone - {e.runlist for e in Job.queue}:
            Job.lists.pop(runlist, None)
        Job.reported &= {e.runlist or e.id for e in Job.queue + Job.urgent}
        Job._updateAborted()
        Job._updateJobState()

    @staticmethod
    def _archiveFailed() -> None:
        "A list goes into the archive once, when all its Entries are finished and one failed or was killed"
        bad: set = {EntryState.FAILED, EntryState.KILLED}
        new: set = {e.runlist or e.id for e in Job.queue + Job.urgent if e.state in bad} - Job.reported
        if not new:
            return
        lists: Dict[str, List[Entry]] = {}
        for e in Job.queue + Job.urgent:
            if (e.runlist or e.id) in new:
                lists.setdefault(e.runlist or e.id, []).append(e)
        for key, entries in lists.items():
            if all(e.state in Job.FINISHED for e in entries):
                Job.reported.add(key)
                failed: List[Entry] = [e for e in entries if e.state in bad]
                Job.errors.add(failed[0].caller, entries, failed)

    @staticmethod
    def _byCaller() -> Dict[str, List[Entry]]:
        for entry in Job.urgent:
            Job._checkUrgent(entry)
        callers: Dict[str, List[Entry]] = {}
        for e in Job.queue + Job.urgent:
            callers.setdefault(e.caller, []).append(e)
        return callers

    @staticmethod
    def _stateOf(entries: List[Entry]) -> str:
        if any(e.state not in Job.FINISHED for e in entries):
            return "RUNNING"
        return "COMPLETED" if all(e.state is EntryState.COMPLETED for e in entries) else "FAILED"

    @staticmethod
    def _updateState(e: Entry) -> None:
        if e.state is EntryState.RUNNING:
            Job._checkUrgent(e)

        elif e.state is EntryState.WAITING_FOR_PARENT:
            parents: List[EntryState] = [Job.Get(p).state for p in e.parents]
            if e.always and e.waitFor:      # a closing step waits for its waitFor to end, however they ended
                ended: bool = all(Job.Get(p).state in Job.FINISHED for p in e.waitFor)
                parents = ([Job.Get(e.dependsOn).state] if e.dependsOn else []) + ([] if ended else [EntryState.RUNNING])
            if EntryState.FAILED in parents or EntryState.KILLED in parents:
                e.state = EntryState.FAILED
            elif all(p is EntryState.COMPLETED for p in parents):
                e.state = EntryState.READY4EXEC

    @staticmethod
    def _updateAborted() -> None:
        failed: List[Entry] = [e for e in Job.queue if e.runlist and e.state in {EntryState.FAILED, EntryState.KILLED}]
        aborted: set = {e.runlist for e in failed}
        cancelled: set = {e.runlist for e in failed if e.ended}         # CANCEL said what is left of them
        for runlist in sorted(aborted - Job.aborted - cancelled):
            log.warning(LogEntry("ABORT", runlist, details=("what is left of this runlist does not run, the closing steps do",)))
        Job.aborted = aborted

    @staticmethod
    def _updateStates() -> None:
        # Parents come before their children, so one pass also propagates FAILED down the chain
        for e in Job.queue:
            Job._updateState(e)

        # One failure aborts the whole runlist: nothing new is started, except the closing steps
        Job._updateAborted()
        if not Job.aborted:
            return
        for e in Job.queue:
            if e.runlist in Job.aborted and not e.always and e.state in {EntryState.WAITING_FOR_PARENT, EntryState.READY4EXEC}:
                e.state = EntryState.FAILED

    @staticmethod
    def _checkUrgent(e: Entry) -> None:
        """Takes over the result of a running Entry, or kills it when its deadline is over. Never touches the queue."""
        if e.state is not EntryState.RUNNING:
            return
        e.command.status()
        if not e.command.running:
            e.state = EntryState.COMPLETED if e.command.exitCode == 0 else EntryState.FAILED
            Job.journal(e, "END")
            if e.state is EntryState.COMPLETED and e.then is not None:
                try:
                    e.then()
                except Exception as ex:     # the step itself is done, whatever follows it
                    Job.journal(e, "THEN", f"what follows failed, {type(ex).__name__}: {ex}")
        elif e.deadlineMs > 0 and time.monotonic() > e.deadline:
            e.command.kill()
            e.command.killed = True
            e.command.status_msg.append("Deadline of " + str(e.deadlineMs) + " ms exceeded, " +
                                        ("process killed" if not e.command.running else "process does not die, given up"))
            e.state = EntryState.KILLED
            Job.journal(e, "END")

    @staticmethod
    def journal(e: Entry, event: str, error: str = "") -> None:
        """The START / END entry of the domain JOB; `error` is what went wrong outside the Command."""
        ran: bool = e.command.didRun
        failed: bool = e.state in {EntryState.FAILED, EntryState.KILLED}
        level: int = logging.DEBUG if e.urgent else logging.INFO
        if error:
            level = logging.WARNING if e.ended else logging.ERROR
        elif failed and not e.urgent:
            level = logging.WARNING if e.state is EntryState.KILLED or e.ended else logging.ERROR
        log.log(level, LogEntry(
            e.action, e.affects, event=event, state=e.state.name, job=Job._ref(e),
            elapsed_ms=e.command.elapsed_ms() if event == "END" and ran else None,
            exit_code=e.command.exitCode if failed and ran else None,
            details=(error,) if error else tuple(e.command.status_msg) if failed else (),
            stderr=e.command.errorLines()[-1].strip() if failed and e.command.errorLines() else ""))

    @staticmethod
    def _ref(e: Entry) -> JobRef:
        return JobRef(e.id, e.drive, "SYS" if e.urgent else "TAPE" if e.tape else "CPU")

    @staticmethod
    def _trimUrgent() -> None:
        # The registry of system commands must not grow without end: the oldest finished ones go first
        if len(Job.urgent) <= Job.URGENT_KEEP:
            return
        for e in Job.urgent:
            Job._checkUrgent(e)
        Job._archiveFailed()
        finished: List[Entry] = [e for e in Job.urgent if e.state in Job.FINISHED]
        for old in finished[:max(0, len(Job.urgent) - Job.URGENT_KEEP)]:
            Job.urgent.remove(old)
            del Job.index[old.id]
            Job.commands.discard(id(old.command))
            Job.reported.discard(old.id)

    @staticmethod
    def _startEntries() -> None:
        running: List[Entry] = [e for e in Job.queue if e.state is EntryState.RUNNING]
        cpuSlots: int = Job.limit - sum(1 for e in running if not e.tape)

        # A drive works strictly in queue order: only its oldest unfinished Entry may start
        nextOnDrive: dict = {}
        for e in Job.queue:
            if e.tape and e.state not in Job.FINISHED:
                nextOnDrive.setdefault(e.tape, e)

        ready: List[Entry] = [e for e in Job.queue if e.state is EntryState.READY4EXEC]
        feeding: set = Job._feedingTape() if any(not e.tape for e in ready) else set()
        # A drive that waits for its data is fed first: nothing else starts that it does not need (checksums of later files
        # would take the disk away from the one it waits for). Once it runs, everything goes on in parallel again.
        needed: set | None | bool = False           # worked out when the first CPU Entry comes: the tape Entries of this pass have started by then
        for e in sorted(ready, key=lambda r: Job._priority(r, feeding)):    # sorted() is stable -> FIFO per priority
            if e.tape:
                if nextOnDrive[e.tape] is not e:
                    continue
            else:
                if needed is False:
                    needed = Job._neededByIdleDrives()
                if cpuSlots <= 0 or (needed is not None and e.id not in needed):
                    continue
                cpuSlots -= 1

            if e.prepare is not None:
                try:
                    e.prepare()
                except Exception as ex:     # whatever the Command needed could not be made: it must not run
                    e.ended = isinstance(ex, JobStop)       # or its job ends on purpose
                    e.error = str(ex) if e.ended else type(ex).__name__ + ": " + str(ex)
                    e.state = EntryState.FAILED
                    Job.journal(e, "END", e.error if e.ended else "prepare failed, " + e.error)
                    continue

            try:
                e.command.start()
            except Exception as ex:         # no process (out of memory, no file descriptor left): this Entry fails, the scheduler goes on
                e.error = type(ex).__name__ + ": " + str(ex)
                e.state = EntryState.FAILED
                Job.journal(e, "END", "the process did not start, " + e.error)
                continue
            e.state = EntryState.RUNNING
            if e.deadlineMs > 0:
                e.deadline = time.monotonic() + e.deadlineMs / 1000
            Job.journal(e, "START")

    @staticmethod
    def _priority(e: Entry, feeding: set) -> int:
        if e.tape:
            return 0    # tape work
        if e.id in feeding:
            return 1    # prepares tape work
        return 2        # everything else

    @staticmethod
    def _neededByIdleDrives() -> set | None:
        """
        The ids of everything the drives without a running data stream wait for, directly or not; None if there is none.
        """
        busy: set = set()
        first: dict = {}        # drive -> its first Entry that waits for its parents
        for e in Job.queue:
            if not e.tape or e.state in Job.FINISHED:
                continue
            if e.state is EntryState.RUNNING and e.command.filesize > 0:
                busy.add(e.tape)
            elif e.state is EntryState.WAITING_FOR_PARENT:
                first.setdefault(e.tape, e)
        waiting: List[Entry] = [e for tape, e in first.items() if tape not in busy]
        if not waiting:
            return None
        needed: set = set()
        todo: List[str] = [p for e in waiting for p in e.parents]
        while todo:
            entryId: str = todo.pop()
            if entryId not in needed:
                needed.add(entryId)
                parent: Entry | None = Job.index.get(entryId)
                if parent is not None:
                    todo.extend(parent.parents)
        return needed

    @staticmethod
    def _feedingTape() -> set:
        """The ids of all Entries a tape Entry waits for, directly or not. Parents come before their children: one pass from the end."""
        feeding: set = set()
        for e in reversed(Job.queue):
            if e.tape or e.id in feeding:
                feeding.update(e.parents)
        return feeding

    @staticmethod
    def _updateJobState() -> None:
        if len(Job.queue) == 0:
            Job._setState(JobState.EMPTY)
        elif any(e.state is EntryState.RUNNING for e in Job.queue):
            Job._setState(JobState.WORKING)
        else:
            Job._setState(JobState.IDLE)

    @staticmethod
    def _setState(new: JobState) -> None:
        if new is not Job.state:
            log.info(LogEntry("CHANGE", change=(Job.state.name, new.name)))
            Job.state = new

class JobScheduler(threading.Thread):

    def __init__(self, delayMs: int) -> None:
        super().__init__(daemon=True)
        self.running: bool = True
        self.delay: int = delayMs
        self.error: str = ""        # the last exception of Refresh(), "" if there was none

    def _asdict(self) -> dict:
        return {"running": self.running, "delay_ms": self.delay, "error": self.error}

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)

    # A bug in Refresh() must not end the thread, nobody would notice: logged once per kind, kept in `error`.
    def run(self) -> None:
        while self.running:
            try:
                Job.Refresh()
            except Exception:
                error: str = traceback.format_exc()
                if error != self.error:
                    log.error(LogEntry("REFRESH", state="FAILED", details=("Job.Refresh() failed, the scheduler goes on", error)))
                self.error = error
            time.sleep(self.delay / 1000)