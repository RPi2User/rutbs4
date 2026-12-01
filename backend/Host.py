import json
import os
import socket
import threading
import time
from datetime import datetime
from typing import Callable, List

import psutil  # type: ignore

from backend.CallCommand import CallCommand
from backend.Job import EntryState, Job
from backend.Log import Log, LogEntry
from backend.Mount import Mount
from backend.Response import Response
from backend.TapeDrive import TapeDrive
from backend.TD_Pool import TD_Pool
from backend.Version import Version


class Host:

    """
    #### === HOST =============================================================

    The logic behind the REST API. Every request ends up here, every public method answers with a `Response`
    that the REST server hands out as it is. The last one is kept in `response`, except those of `heartbeat()` (polled all the
    time), `status()` (it holds the last one, it would grow with every call), `jobs()`, `errors()` and `log()` (big).

    **The heartbeat** (`start()`, every `HEARTBEAT` seconds) is what looks at the host: it removes what the last one asked
    from the registry (`Job.PollCaller()`), looks for drives (a new one is reserved at once, see `TD_Pool`), asks every idle
    drive what changed (`TapeDrive.poll()`), and takes the load, the mounts and the jobs. `status()`, `drives()` and
    `mounts()` answer with what the last beat saw, with its `timestamp`; they ask nobody.

    **The drives are ours as long as tbkd runs**: `shutdown()`, the end of the server, gives them back. It ends the heartbeat,
    waits for a rewind, eject or load that runs (they cannot be killed), stops everything else and releases every drive. After
    a crash a drive stays reserved until the next `shutdown()` of this host.

    The host is online whatever its drives do: a search that fails or a drive that cannot describe itself is part of the answer
    (and of the log), never an exception.

    `Host(machine_id=..., pool=..., tocDir=...)`: the file with the fingerprint of the host, what finds the drives (the tests
    hand in fakes) and the directory of the TOC library. The fingerprint is the caller of the batch jobs of the host (`Job.host`).

    | `Host.`                 | Description                                                                             |
    |-------------------------|-----------------------------------------------------------------------------------------|
    | `response`              | the last answer, status 0 before the first                                              |
    | `start()`, `stop()`     | makes the TOC library; the heartbeat in its own thread: at once, then every `interval` s |
    | `beat()`                | one heartbeat, returns what it saw                                                      |
    | `shutdown()`            | the end: no heartbeat, nothing runs any more, every drive is released                   |
    | `greeter()`             | 200, `Host.GREETING` as text                                                            |
    | `heartbeat()`           | 200, empty (is the host there?)                                                         |
    | `status()`              | 200, `_asdict()` as JSON: the host, its load, drives, mounts, jobs                      |
    | `drives()`              | 200, `timestamp`, `tape_drives` and the `messages` of the search; 204: none, no error   |
    | `mounts()`              | 200, `timestamp` and `mounts` (`Mount`, bytes), without tmpfs, devtmpfs and efivarfs    |
    | `jobs()`                | 200, the registry by caller (`Job.Lists()`), as it is now                               |
    | `errors()`              | 200, the error archive (`Job.Errors()`)                                                 |
    | `deleteError(errorId)`  | 200, or 404 if there is no such error                                                   |
    | `deleteErrors()`        | 200, says how many were deleted                                                         |
    | `version()`             | 200, `Version._asdict()` as JSON                                                        |
    | `setThreadlimit(count)` | 200, sets `Job.limit`; 400 if `count` is not between 1 and the threads of the host      |
    | `debug()`               | 418, nothing to debug; with `Host.DEBUG` 400, the place to try something out            |
    | `log(after)`            | 200, `Log.entries()` with a number above `after` as JSON; 400 if `after` is no number   |
    """

    DEBUG: bool = False
    GREETING: str = "THIS IS A TBKD BACKEND!"
    MACHINE_ID: str = "/etc/machine-id"
    HIDDEN_FILESYSTEMS = ("tmpfs", "devtmpfs", "efivarfs")
    HEARTBEAT: float = 30           # seconds between two looks at the host
    STOP_WAIT: float = 150          # seconds a stop waits for the drives (rewind, eject, a busy one), see tbkd.service
    BUSY_RETRY: float = 1           # seconds between two tries to release a busy drive
    BEAT_WAIT: float = 10           # and for a heartbeat that runs, a hung drive must not hold the stop
    TOC_DIR: str = "/var/lib/tbkd/tocs"

    def __init__(self, machine_id: str = MACHINE_ID, pool: Callable[[], TD_Pool] = TD_Pool, tocDir: str = TOC_DIR) -> None:
        self.response: Response = Response(response="", mimetype="text/plain", status=0)
        self.uuid: str = self._read(machine_id)
        Job.host = self.uuid or "host"
        self.tocDir: str = tocDir
        self.pool: TD_Pool | None = None
        self._newPool: Callable[[], TD_Pool] = pool
        self.problem: str = ""          # why the last search for drives failed, "" if it did not
        self.snapshot: dict = {}        # what the last heartbeat saw
        self._silent: set = set()       # drives whose heartbeat failed, in the log already
        self._beating: threading.Lock = threading.Lock()
        self._stopped: threading.Event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self, interval: float = HEARTBEAT) -> None:
        self._openLibrary()
        self._stopped.clear()
        self._thread = threading.Thread(target=self._heartbeats, args=(interval,), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stopped.set()
        if self._thread is not None:
            self._thread.join(self.BEAT_WAIT)
            self._thread = None

    def shutdown(self) -> None:
        Job.Stop()          # first: from here on nothing new starts, no closing step of a job that is being stopped either
        self.stop()
        end: float = time.monotonic() + self.STOP_WAIT      # one limit for all the waiting
        self._awaitDrives(end)
        Job.Flush()         # asks every command to end, and kills what does not
        for drive in list(self.pool.drives) if self.pool else []:
            try:
                self._release(drive, end)
            except Exception as ex:
                Log.get("TAPE").error(LogEntry("RELEASE", drive.path, state="FAILED", details=(f"{type(ex).__name__}: {ex}",)),
                                      exc_info=True)

    def _release(self, drive: TapeDrive, end: float) -> None:
        """
        A drive is busy for a while after a `dd` that wrote to it was ended (it empties its buffer: 8 s measured on the
        LTO-3): the release is asked again until it is free. Another refusal, or the end of the waiting, is in the log.
        """
        while not drive.release() and "EBUSY" in drive.error and time.monotonic() < end:
            time.sleep(self.BUSY_RETRY)

    def _awaitDrives(self, end: float) -> None:
        "A rewind, eject or load is a call that cannot be interrupted: it is waited for, the drive is in a known state then."
        with Job.lock:
            calls = [e.command for e in Job.queue if e.tape and e.state is EntryState.RUNNING and isinstance(e.command, CallCommand)]
        for call in calls:
            call.status()
            if call.running:
                Log.get("TAPE").info(LogEntry("WAIT", call.cmd))
            while call.running and time.monotonic() < end:
                time.sleep(0.05)
                call.status()

    def beat(self) -> dict:
        with self._beating:
            return self._look()

    def _asdict(self) -> dict:
        seen: dict = self._seen()
        return {**{key: value for key, value in seen.items() if key != "messages"},
                "thread_limit": Job.limit, "last_response": self.response._asdict()}

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)

    def greeter(self) -> Response:
        return self._answer(self._text(200, Host.GREETING))

    def heartbeat(self) -> Response:
        return self._text(200, "")

    def version(self) -> Response:
        return self._answer(self._json(Version._asdict()))

    def status(self) -> Response:
        return self._json(self._asdict())

    def drives(self) -> Response:
        seen: dict = self._seen()
        if not seen["tape_drives"] and not any(m.startswith("[ERROR]") for m in seen["messages"]):
            return self._answer(self._text(204, ""))
        return self._answer(self._json({key: seen[key] for key in ("timestamp", "tape_drives", "messages")}))

    def mounts(self) -> Response:
        seen: dict = self._seen()
        return self._answer(self._json({key: seen[key] for key in ("timestamp", "mounts")}))

    def jobs(self) -> Response:
        return self._json(Job.Lists())

    def errors(self) -> Response:
        return self._json(Job.Errors())

    def deleteError(self, errorId: str) -> Response:
        if not Job.Forget(errorId):
            return self._answer(self._text(404, "No such error"))
        Log.get("REST").info(LogEntry("DELETE_ERROR", errorId))
        return self._answer(self._text(200, "Error deleted"))

    def deleteErrors(self) -> Response:
        count: int = Job.Forget()
        Log.get("REST").info(LogEntry("DELETE_ERRORS", details=(f"{count} errors",)))
        return self._answer(self._text(200, f"{count} errors deleted"))

    def setThreadlimit(self, count: int) -> Response:
        threads: int = Job.DEFAULT_THREADLIMIT
        if not 1 <= count <= threads:
            return self._answer(self._text(400, f"ThreadLimit out of range, 1 to {threads}! Currently: {Job.limit}"))
        Log.get("REST").info(LogEntry("CHANGE", "thread limit", change=(str(Job.limit), str(count))))
        Job.limit = count
        return self._answer(self._text(200, f"ThreadLimit set: {count} of {threads}"))

    def debug(self) -> Response:
        if Host.DEBUG:      # THIS is the entry point
            return self._answer(self._text(400, ""))
        return self._answer(self._text(418, "No Bugs found"))

    def log(self, after: str = "0") -> Response:
        try:
            number: int = int(after)
        except ValueError:
            return self._text(400, "after is no number")
        return self._json(Log.entries(number))

    def _openLibrary(self) -> None:
        try:
            os.makedirs(self.tocDir, mode=0o700, exist_ok=True)
            Log.get("TOC").info(LogEntry("OPEN", self.tocDir, details=("TOC library",)))
        except OSError as ex:       # the host is online anyway
            Log.get("TOC").error(LogEntry("OPEN", self.tocDir, state="FAILED", details=("the TOC library cannot be made", str(ex))))

    def _heartbeats(self, interval: float) -> None:
        while not self._stopped.is_set():
            try:
                self.beat()
            except Exception:       # the next one tries again, the thread never ends by itself
                Log.get("REST").exception(LogEntry("HEARTBEAT", state="FAILED"))
            self._stopped.wait(interval)

    def _seen(self) -> dict:
        "What the last heartbeat saw. Before the first one has seen anything it is awaited, or made."
        if not self.snapshot:
            with self._beating:
                if not self.snapshot:
                    self._look()
        return self.snapshot

    def _look(self) -> dict:
        Job.Recycle(Job.PollCaller())       # what the last beat asked is old now
        drives: List[dict] = self._tapeDrives()
        self.snapshot = {                   # replaced as a whole: a request sees one beat or the next
            "timestamp": self._now(),
            "hostname": socket.gethostname(),
            "host_uuid": self.uuid,
            "ip_addr": self._address(),
            "uptime": int(time.time() - psutil.boot_time()),
            "cpu_by_core": psutil.cpu_percent(interval=0.1, percpu=True),     # measured now: without the interval it needs an earlier call
            "thread_count": Job.DEFAULT_THREADLIMIT,
            "mem": psutil.virtual_memory()._asdict(),
            "load": list(os.getloadavg()),
            "tape_drives": drives,
            "messages": (self.pool.messages if self.pool else []) + ([self.problem] if self.problem else []),
            "mounts": self._mounts(),
            "jobs": Job.Summary(),
            "errors": len(Job.Errors()),
        }
        return self.snapshot

    @staticmethod
    def _mounts() -> List[dict]:
        try:
            return [m._asdict() for m in Mount.list() if m.fstype not in Host.HIDDEN_FILESYSTEMS]
        except Exception as ex:
            Log.get("REST").error(LogEntry("LIST", "mounts", state="FAILED", details=(f"{type(ex).__name__}: {ex}",)))
            return []

    def _gather(self) -> None:
        "Looks for the drives. What goes wrong is kept in `problem`, the drives that are known stay."
        try:
            if self.pool is None:
                self.pool = self._newPool()     # looks for the drives itself
            else:
                self.pool.gatherDrives()
            self.problem = ""
        except Exception as ex:
            problem: str = "[ERROR] the search for drives failed, " + type(ex).__name__ + ": " + str(ex)
            if problem != self.problem:         # once, not with every request
                Log.get("TAPE").error(LogEntry("SEARCH", "drives", state="FAILED", details=(problem,)), exc_info=True)
            self.problem = problem

    def _tapeDrives(self) -> List[dict]:
        with Job.lock:      # the scheduler does not change the drives while they are looked for
            self._gather()
        seen: List[dict] = []
        for drive in list(self.pool.drives) if self.pool else []:
            with Job.lock:  # nor does it start a dd while the drive is asked, that would find the device busy
                self._poll(drive)
                seen.append(self._describe(drive))
        return seen

    def _poll(self, drive: TapeDrive) -> None:
        try:
            drive.poll()
            self._silent.discard(drive.path)
        except Exception as ex:
            if drive.path not in self._silent:      # once, not with every beat
                self._silent.add(drive.path)
                Log.get("TAPE").error(LogEntry("ASK", drive.path, state="FAILED", details=(f"{type(ex).__name__}: {ex}",)),
                                      exc_info=True)

    @staticmethod
    def _describe(drive: TapeDrive) -> dict:
        try:
            return drive._asdict()
        except Exception as ex:     # it stays in the list, with what is wrong with it
            return {"environment": {"path": drive.path}, "error": type(ex).__name__ + ": " + str(ex)}

    @staticmethod
    def _read(path: str) -> str:
        try:
            with open(path) as f:
                return f.read().strip()
        except OSError as ex:
            Log.get("REST").warning(LogEntry("READ", path, state="FAILED", details=("the host has no fingerprint", str(ex))))
            return ""

    @staticmethod
    def _address() -> str:
        "The address of this host towards its default route. Connecting a UDP socket sends nothing."
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("192.0.2.1", 9))
                return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"

    @staticmethod
    def _now() -> str:
        return datetime.now().astimezone().isoformat(timespec="milliseconds")

    @staticmethod
    def _json(data) -> Response:
        return Response(response=json.dumps(data), mimetype="application/json", status=200)

    @staticmethod
    def _text(status: int, text: str) -> Response:
        return Response(response=text, mimetype="text/plain", status=status)

    def _answer(self, response: Response) -> Response:
        "keeps it and returns this very one: requests run in threads, `self.response` may be another one's a moment later"
        self.response = response
        return response
