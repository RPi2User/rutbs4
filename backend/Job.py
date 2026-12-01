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

class Entry():

    """
    #### === ENTRY ============================================================

    Entry.__init__(command: Command, tape: str = "", dependsOn: str = "", runlist: str = "", always: bool = False,
                   prepare: Callable[[], None] | None = None, waitFor: List[str] | None = None,
                   startAfterCreate: bool = False, deadlineMs: int = 0, drive: str = "", action: str = "", affects: str = ""):
    - Requires
        - A Command that has not been started yet
    - Supports
        - tape:      id of the drive if this Command uses it (scheduling: one at a time, in order)
        - action, affects: what the step does and to what, e.g. `WRITE` and the file, for the log and the registry.
                     Without an `action` the Command says both (`Command.describe()`)
        - drive:     id of the drive (its wwid) whose request the Entry belongs to, also for checksum,
                     encryption and closing steps. A tape Entry belongs to its own drive. `""` = no drive
        - dependsOn: id of the parent Entry, which must be COMPLETED first
        - waitFor:   ids of further Entries that must be COMPLETED first (a barrier: "all checksums are done")
        - runlist:   id of the request this Entry belongs to (e.g. one tape write)
        - always:    closing step, runs even if its runlist was aborted
        - prepare:   called right before the Command starts, e.g. to write the file the Command
                     reads. If it raises, the Entry FAILED and the Command never ran
        - then:      called once, after the Command COMPLETED (not otherwise). What follows a step never
                     fails it: if it raises, that is an ERROR in the log
        - startAfterCreate: the constructor starts the Command as its last step (urgent Entry,
                     see `Job.Add(urgent=True)`); the Entry is RUNNING from the first moment
        - deadlineMs: killed this long after the start, state KILLED (and the runlist is aborted like after a failure). Urgent Entries always
                     have one; a queued Entry only if it is given, `0` = no limit (a drive that hangs must not hold the queue for ever)

    | Var              | Type         | Description                                     |
    |------------------|--------------|-------------------------------------------------|
    | `self.id`        | `str`        | UUID, returned by `Job.Add()`                   |
    | `self.command`   | `Command`    | The work itself                                 |
    | `self.action`    | `str`        | What it does, see `action` above                |
    | `self.affects`   | `str`        | To what, see `affects` above                    |
    | `self.tape`      | `str`        | Drive id, `""` for CPU/Disk work                |
    | `self.drive`     | `str`        | Drive id of the request, see `drive` above      |
    | `self.caller`    | `str`        | Who asked for it, see `Job`, `""` if unknown    |
    | `self.dependsOn` | `str`        | Parent id, `""` if there is no parent           |
    | `self.waitFor`   | `List[str]`  | Further ids to wait for, `[]` if none           |
    | `self.runlist`   | `str`        | Request id, `""` if the Entry stands alone      |
    | `self.always`    | `bool`       | `True`: is not aborted with its runlist         |
    | `self.prepare`   | `callable`   | Runs just before the start, `None` if unused    |
    | `self.error`     | `str`        | Why `prepare` failed, `""` otherwise            |
    | `self.urgent`    | `bool`       | Started at once, outside the queue and the slots |
    | `self.deadlineMs`| `int`        | Time until the kill, `0` = none (queued work)   |
    | `self.state`     | `EntryState` | See `Job` for the state flow                    |
    """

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
    #### === JOB ==============================================================

    Job schedules Commands. There is ONE queue for the whole host, so the
    thread limit holds no matter how many requests are queued.
    Each Entry may depend on ONE parent Entry (`dependsOn`) and may in addition wait for a list of
    others (`waitFor`, e.g. an Entry that starts when all checksums are done). A closing step (`always`)
    waits for its `waitFor` to end, however they ended.
    Parents must be added before their children, so the queue is always in
    dependency order and a single pass over it resolves the whole tree.

    Example (write a file to tape):
        c = Job.Add(Command("sha256sum a"))
        e = Job.Add(Command("encrypt a"),         dependsOn=c)
        w = Job.Add(Command("dd ... of=/dev/nst0"), tape="/dev/nst0", dependsOn=e)
        ...
        Job.Work()

    State flow of an Entry:
        WAITING_FOR_PARENT --all parents COMPLETED--> READY4EXEC --> RUNNING --> COMPLETED
                           --a parent FAILED-------> FAILED                 --> FAILED (exitCode != 0)

    Runlist:
        All Entries of one request (e.g. "write this folder to that tape") share a runlist id.
        If one of them fails, the request is aborted: every Entry of the runlist that has
        not been started yet fails as well, running ones finish. Entries added with
        always=True are closing steps (final TOC, rewind) and still run.
        Other runlists are not affected.

    Urgent (system commands):
        Small requests (a few random bytes, `stat`, `findmnt`, a SCSI query) must not wait for a slot.
        `Job.Add(cmd, urgent=True)` starts the Command at once, in the caller's thread, outside the queue
        and outside `Job.limit`; the Entry lives in its own list (`Job.urgent`, the last
        `URGENT_KEEP` finished ones are kept). Whoever looks at it (`Job.Get()`, `Job.Refresh()`)
        enforces the deadline: SIGTERM, SIGKILL, then the Entry is KILLED, a process that
        does not die is given up. `Job.Run(cmd)` is Add + wait for the result.
        An urgent Entry takes no part in dependencies, runlists, drives or `prepare`, so it can be
        used from constructors and from `prepare` hooks (they run under the Job lock).
        Not for the regular case: whatever is needed often belongs in a small list that is
        refreshed periodically. Never rewind, eject, dd, checksum or encryption.

    Scheduling (every tick, in this order):
        1. Tape Entries          -> one Entry per drive, strictly in the order they were added,
                                    so the order on tape is known before anything is written
        2. Entries feeding tape  -> e.g. checksum/encryption before a tape write
        3. Everything else       -> e.g. decrypt/verify after the tape
        Same priority: first come, first serve. CPU work is limited by `Job.limit`.
        A drive that waits for its data (no data stream runs on it, and an Entry of it waits for a parent) is fed alone: only what that
        Entry needs, directly or not, is started, nothing else, so the checksums of later files do not take the disk from the one it
        waits for. Once the stream runs, everything goes on in parallel again.

    Callers, and how long results live:
        Every job list belongs to a caller: the work on a tape to the fingerprint of that tape (there is no tape job without
        one), a batch job of the host (e.g. format) to `Job.host`, and what the host asks on its own (the heartbeat, every
        Entry without a runlist, every urgent one) to `Job.PollCaller()`. The results of a caller are kept until it asks for
        something new: `NewList()` removes the finished Entries of that caller, and refuses (`JobBusy`) while one of its
        Entries is not finished. The heartbeat does the same for the poll caller with `Recycle()`.
        A list that ends with a failed or killed Entry goes into the error archive (`Job.errors`, see ErrorArchive), where
        it stays until it is deleted (`Forget()`) or tbkd restarts. An urgent Entry is a list of its own.

    | `Job.`             | Description                                              |
    |--------------------|----------------------------------------------------------|
    | `Job.Add()`        | Adds a Command, returns the Entry id (`urgent=True`: starts it now) |
    | `Job.NewList()`    | A new job list of a caller: removes its old results, returns the runlist id |
    | `Job.Recycle()`    | Removes the finished Entries of a caller                 |
    | `Job.Lists()`      | The registry by caller; `Summary()` without the Entries  |
    | `Job.Errors()`     | The error archive; `Forget()` deletes one error or all   |
    | `Job.Run()`        | Urgent Command, blocks, returns the finished Command     |
    | `Job.Occupied()`   | True if an Entry of a drive is waiting or running               |
    | `Job.Failed()`     | True if an Entry of a runlist failed (closing steps excluded) |
    | `Job.Get()`        | Returns the Entry of an id, raises LookupError           |
    | `Job.Registry()`   | Returns all Entries as dict                              |
    | `Job.Flush()`      | Kills & removes all, or (killRunning=False) removes done; `drive=` limits it to one drive |
    | `Job.Refresh()`    | One scheduler tick: update states, start Entries         |
    | `Job.Wait()`       | Blocks until the given Entries are COMPLETED or FAILED   |
    | `Job.Work()`       | Starts the JobScheduler thread (calls Refresh)           |
    | `Job.Stop()`       | Stops the JobScheduler thread                            |
    | `Job.KillAtExit()` | For command line programs: nothing keeps running when they end |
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
        """
        An urgent Entry and the wait for it. Returns the finished Command: check its `exitCode`
        (a killed Command has the exit code of the signal, or -1 if it could not be killed;
        `status_msg` says why). Does not drive the queue, so it is safe inside `prepare` hooks.
        """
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
    def NewList(caller: str, runlist: str = "") -> str:
        """
        The next job list of `caller` (a tape fingerprint, or `Job.host`): the results of its last one are removed. Returns the
        runlist id (the given one, else a new one) for the Entries. JobBusy while an Entry of the caller is not finished.
        Whoever shares the caller with others holds `Job.lock` from here until its Entries are added.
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
        """
        Removes Entries of both lists: all of them, or with `drive` only those of that drive (the
        request of another drive keeps running). killRunning=True kills the running ones first,
        False removes the finished ones only.
        """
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
        """
        Blocks until all given Entries are COMPLETED or FAILED, and drives the scheduler
        itself, so it works with or without Job.Work(). timeoutSec 0 = wait forever.
        Returns False on timeout.
        """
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
        """
        For command line programs, main thread only. Every Command has its own process group, so Ctrl+C or a closed
        terminal reaches only the program itself: it takes what is running with it. An ignored SIGHUP (nohup) stays ignored.
        """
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
        aborted: set = {e.runlist for e in Job.queue if e.runlist and e.state in {EntryState.FAILED, EntryState.KILLED}}
        for runlist in sorted(aborted - Job.aborted):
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
        """
        One log entry of the domain JOB when an Entry starts (`START`) and ends (`END`), see `LogEntry`. Read side by side the
        entries show what ran at the same time. Urgent system commands are DEBUG, they would only be noise. `error` is what went
        wrong outside the Command: it could not be started (`END`), or what follows it failed (`THEN`). `exit_code`, `details`
        and `stderr` (its last line) are filled only if something went wrong.
        """
        ran: bool = e.command.didRun
        failed: bool = e.state in {EntryState.FAILED, EntryState.KILLED}
        level: int = logging.DEBUG if e.urgent else logging.INFO
        if error:
            level = logging.ERROR
        elif failed and not e.urgent:
            level = logging.WARNING if e.state is EntryState.KILLED else logging.ERROR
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
                    e.error = type(ex).__name__ + ": " + str(ex)
                    e.state = EntryState.FAILED
                    Job.journal(e, "END", "prepare failed, " + e.error)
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
        What the drives wait for. A drive is busy while a data stream runs on it (an Entry with a known size, a `dd`); a rewind or a
        TOC does not count, they take seconds. An idle drive with an Entry that waits for its parents needs those parents, directly or
        not: the ids of all of them. None if no drive is idle in this sense.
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

    # This method calls Job.Refresh() every n ms. A bug in Refresh() must not end the thread: nobody would notice that nothing
    # runs any more. The error is printed (once per kind) and kept in `error`, then it goes on.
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