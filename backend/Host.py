import json
import os
import socket
import threading
import time
from datetime import datetime
from enum import Enum
from typing import Callable, Dict, List, Tuple

import psutil  # type: ignore

from backend.BlockSizeBenchmark import BlockSizeBenchmark
from backend.CallCommand import CallCommand
from backend.Checksum import ChecksumType
from backend.Encryption import E_Mode
from backend.FormatJob import FormatJob
from backend.Job import EntryState, Job, JobBusy
from backend.Log import Log, LogEntry
from backend.Mount import Mount
from backend.ReadJob import ReadJob
from backend.Response import Response
from backend.TableOfContent import TOC_WrongPassphrase
from backend.Tape import E_Tape
from backend.TapeDrive import TapeDrive
from backend.TD_Pool import TD_Pool
from backend.Version import Version
from backend.WriteJob import WriteJob


class Host:

    """
    The logic behind the REST API: every public method answers with a `Response`. The heartbeat looks at host and
    drives every `HEARTBEAT` seconds, the requests answer from what it saw; `shutdown()` releases the drives.
    See docs/backend/Host.md.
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
        self.requests: Dict[str, Tuple[str, ReadJob | WriteJob | FormatJob | BlockSizeBenchmark]] = {}     # drive id -> the last request of the drive and its job
        self.looks: Dict[str, ReadJob] = {}         # drive id -> the last look at the TOC of its tape, by the heartbeat or toc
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
            if drive is None:       # gone
                continue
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

    def drive(self, index: int) -> Response:
        "One drive as it is now, from its steps and the last heartbeat; it is asked only which tape a finished load brought."
        drive: TapeDrive | None = self._drive(index)
        if drive is None:
            return self._noDrive(index)
        with Job.lock:
            return self._json({"timestamp": self._now(), "tape_drive": self._describe(drive)})

    # Each step of a drive has its own rule: it is refused (409) unless the tape is in a state where it makes sense. The
    # drive is asked what is in it right before, the heartbeat's look can be 30 s old. UNKNOWN (the drive does not
    # say) is no reason to refuse, as for a job. Queued, not waited for: the state of the drive shows how it went.

    def rewind(self, index: int) -> Response:
        "A loaded tape to its begin."
        drive: TapeDrive | None = self._drive(index)
        if drive is None:
            return self._noDrive(index)
        with Job.lock:          # nothing is queued for the drive between the look and the step
            refusal: str = self._orders(drive) or {
                E_Tape.NO_TAPE: "no tape in the drive",
                E_Tape.UNLOADED: "the cartridge is not loaded",
                E_Tape.NOT_READY: "the drive is not ready: loading or unloading a tape, or a fault",
            }.get(self._tapeNow(drive), "")
            if not refusal:
                drive.Rewind()
        return self._queued("Rewind", refusal)

    def eject(self, index: int) -> Response:
        "A loaded tape out of the drive; an unloaded one is out already, the drive refuses a second eject (EIO)."
        drive: TapeDrive | None = self._drive(index)
        if drive is None:
            return self._noDrive(index)
        with Job.lock:
            refusal: str = self._orders(drive) or {
                E_Tape.NO_TAPE: "no tape in the drive",
                E_Tape.UNLOADED: "the cartridge is unloaded already",
                E_Tape.NOT_READY: "the drive is not ready: loading or unloading a tape, or a fault",
            }.get(self._tapeNow(drive), "")
            if not refusal:
                drive.Eject()
        return self._queued("Eject", refusal)

    def load(self, index: int) -> Response:
        "The cartridge that sits unloaded in the drive, after an eject; a drive loads an inserted one by itself."
        drive: TapeDrive | None = self._drive(index)
        if drive is None:
            return self._noDrive(index)
        with Job.lock:
            refusal: str = self._orders(drive) or {
                E_Tape.ONLINE: "a tape is loaded",
                E_Tape.WRITE_PROTECT: "a tape is loaded",
                E_Tape.NO_TAPE: "no cartridge in the drive",
                E_Tape.NOT_READY: "the drive is not ready: loading or unloading a tape, or a fault",
            }.get(self._tapeNow(drive), "")
            if not refusal:
                drive.Load()
        return self._queued("Load", refusal)

    def reservation(self, index: int, reserve: bool) -> Response:
        "`release` gives the drive back to the operator (the heartbeat does not take it again), `reserve` takes it again."
        drive: TapeDrive | None = self._drive(index)
        if drive is None:
            return self._noDrive(index)
        what: str = "Reserve" if reserve else "Release"
        with Job.lock:          # the scheduler starts no dd while the drive is asked
            refusal: str = self._orders(drive, released=False)
            if not refusal and not (drive.reserve() if reserve else drive.release()):
                refusal = drive.error
        if refusal:
            return self._answer(self._text(409, what + " refused: " + self._clause(refusal)))
        return self._answer(self._text(200, "Drive " + what.lower() + "d"))

    def toc(self, index: int) -> Response:
        "The leading TOC: which tape it is, before a restore asks for the passphrase. A job of the host, answered at once."
        drive: TapeDrive | None = self._drive(index)
        if drive is None:
            return self._noDrive(index)
        job: ReadJob = ReadJob(drive, tocDir=self.tocDir)
        with Job.lock:          # nothing is queued for the drive between the look and the job
            refusal: str = self._orders(drive) or self._running(drive)
            try:
                if not refusal:
                    job.look()      # the tape is asked first: refused without a usable one
                    self.requests[drive.id] = ("toc", job)
                    self.looks[drive.id] = job
            except JobBusy:
                refusal = "another look of the drive runs"
            except ValueError as ex:
                refusal = str(ex)
        return self._queued("TOC", refusal)

    def write(self, index: int, body: dict | None) -> Response:
        """
        A directory onto the tape that `toc` looked at, from its begin: the job of the tape, answered at once. The source
        is scanned during the request, so what it refuses comes back at once.
        """
        drive: TapeDrive | None = self._drive(index)
        if drive is None:
            return self._noDrive(index)
        wrong: str = self._wrongBody(body, {"source": str, "passphrase": str, "encryption": E_Mode, "checksum": ChecksumType,
                                            "eject": bool}, "source")
        if wrong:
            return self._answer(self._text(400, "Write refused: " + wrong))
        # unencrypted unless a passphrase is given, then AES256CBC unless named; SHA256 unless named: a weak CPU may skip both
        passphrase: str = body.get("passphrase") or ""
        named: str | None = body.get("encryption")
        encryption: E_Mode = E_Mode[named.upper()] if named else E_Mode.AES256CBC if passphrase else E_Mode.NONE
        checksum: ChecksumType = ChecksumType[(body.get("checksum") or "SHA256").upper()]
        if (encryption is E_Mode.NONE) == bool(passphrase):
            return self._answer(self._text(400, "Write refused: encryption " + encryption.name +
                                           (" takes no passphrase" if passphrase else " needs a passphrase")))
        with Job.lock:
            refusal, look = self._looked(drive)
        if refusal:
            return self._queued("Write", refusal)
        try:            # scans the source, makes the keys: no lock meanwhile, the drives go on
            job: WriteJob = WriteJob(body["source"], drive, passphrase, tocDir=self.tocDir, checksum=checksum,
                                     encryption=encryption, eject=bool(body.get("eject")), unencrypted=encryption is E_Mode.NONE)
        except (ValueError, SystemError) as ex:
            return self._answer(self._text(400, "Write refused: " + self._clause(str(ex))))
        with Job.lock:          # asked again after the scan; nothing is queued for the drive between the check and the job
            refusal, look = self._looked(drive)
            try:
                if look is not None:
                    job.queue(look.fingerprint, seen=look.header)       # the tape is asked first; the job reads its TOC again
                    self.requests[drive.id] = ("write", job)
                    del self.looks[drive.id]            # the write replaces the TOC: the heartbeat looks again after it
            except JobBusy:
                refusal = "a job of the tape runs"
            except ValueError as ex:
                refusal = str(ex)
        return self._queued("Write", refusal)

    def restore(self, index: int, body: dict | None) -> Response:
        """
        The whole tape into a directory, from the look of the drive: the passphrase opens the TOC the look kept, nothing
        is read from the tape before the job runs. The job of the tape, answered at once.
        """
        drive: TapeDrive | None = self._drive(index)
        if drive is None:
            return self._noDrive(index)
        wrong: str = self._wrongBody(body, {"target": str, "passphrase": str, "validate": bool}, "target")
        if wrong:
            return self._answer(self._text(400, "Restore refused: " + wrong))
        passphrase: str = body.get("passphrase") or ""
        with Job.lock:          # nothing is queued for the drive between the check and the job; the target files are made here
            refusal, look = self._looked(drive)
            if look is not None:
                cipher: str = look.header.get("body_cipher", "NONE")
                if (cipher == "NONE") == bool(passphrase):
                    return self._answer(self._text(400, "Restore refused: " + (
                        "the tape is not encrypted, it takes no passphrase" if passphrase else
                        "the tape is encrypted (" + cipher + "), it needs a passphrase")))
                job: ReadJob = ReadJob.after(look, body["target"])
                try:
                    job.queue(passphrase, validate=body.get("validate") is not False)     # also the one who knows better
                    self.requests[drive.id] = ("restore", job)
                except TOC_WrongPassphrase:
                    return self._answer(self._text(400, "Restore refused: wrong passphrase"))
                except JobBusy:
                    refusal = "a job of the tape runs"
                except (ValueError, OSError) as ex:     # the target: a file exists, too small, cannot be made
                    refusal = str(ex)
        return self._queued("Restore", refusal)

    def format(self, index: int) -> Response:
        """
        A BLANK TOC at the begin of the tape, which ends what is on it: a job of the drive, answered at once. It needs no
        look and asks for nothing, whoever asks for it has decided. The heartbeat looks at the tape again after it.
        """
        drive: TapeDrive | None = self._drive(index)
        if drive is None:
            return self._noDrive(index)
        job: FormatJob = FormatJob(drive, tocDir=self.tocDir)
        with Job.lock:          # nothing is queued for the drive between the check and the job
            refusal: str = self._orders(drive) or self._running(drive)
            try:
                if not refusal:
                    job.queue()         # the tape is asked first: refused without a usable one, or a write protected one
                    self.requests[drive.id] = ("format", job)
                    self.looks.pop(drive.id, None)      # the format replaces the TOC: the heartbeat looks again after it
            except JobBusy:
                refusal = "another job of the drive runs"
            except ValueError as ex:
                refusal = str(ex)
        return self._queued("Format", refusal)

    def benchmark(self, index: int, body: dict | None) -> Response:
        """
        The write rate per block size from the begin of the tape, which ends what is on it: a job of the drive, answered
        at once. It asks for nothing; the heartbeat looks at the tape again after it, which then needs a format.
        """
        drive: TapeDrive | None = self._drive(index)
        if drive is None:
            return self._noDrive(index)
        wrong: str = self._wrongBody(body, {"seconds": int, "blocksizes": list})
        if wrong:
            return self._answer(self._text(400, "Benchmark refused: " + wrong))
        seconds: int = body.get("seconds") or BlockSizeBenchmark.SECONDS                     # type: ignore
        candidates: List[int] = [kib * 1024 for kib in body.get("blocksizes") or []]         # type: ignore
        with Job.lock:          # the benchmark asks the drive when it is made: not while it has orders
            refusal: str = self._orders(drive) or self._running(drive)
            try:
                if not refusal:
                    bench: BlockSizeBenchmark = BlockSizeBenchmark(drive, seconds, candidates=candidates or None)
                    bench.queue()       # the tape is asked first: refused without a usable one, or a write protected one
                    self.requests[drive.id] = ("benchmark", bench)
                    self.looks.pop(drive.id, None)      # the tape loses its TOC: the heartbeat looks again after it
            except JobBusy:
                refusal = "another job of the drive runs"
            except ValueError as ex:
                refusal = str(ex)
        return self._queued("Benchmark", refusal)

    def job(self, index: int) -> Response:
        "The last request of the drive and how it went, kept by its job: the registry may have forgotten the entries."
        drive: TapeDrive | None = self._drive(index)
        if drive is None:
            return self._noDrive(index)
        if drive.id not in self.requests:
            return self._text(204, "")
        request, job = self.requests[drive.id]
        with Job.lock:      # its steps ask their commands, as the scheduler does
            body: dict = {"timestamp": self._now(), "request": request, "job": job._asdict()}
        return self._json(body)

    def end(self, index: int, abort: bool) -> Response:
        """
        `cancel` ends the job of the drive cleanly, `abort` at once, the emergency stop: the last request of a client,
        else the heartbeat's look. Answered at once; `job` shows how it ends.
        """
        drive: TapeDrive | None = self._drive(index)
        if drive is None:
            return self._noDrive(index)
        last: Tuple[str, ReadJob | WriteJob | FormatJob | BlockSizeBenchmark] | None = self.requests.get(drive.id)
        with Job.lock:          # the job cannot end between the look at it and the cancel
            running = [j for j in (last[1] if last else None, self.looks.get(drive.id)) if j is not None and j.state == "RUNNING"]
            refusal: str = "" if running else "no job of the drive runs"
            try:
                if running:
                    running[0].cancel(abort=abort)
            except ValueError as ex:
                refusal = str(ex)
        return self._queued("Abort" if abort else "Cancel", refusal)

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
        Job.Recycle(Job.PollCaller())       # what the last beat asked is old now; the drives keep their steps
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
        seen: List[dict | None] = []
        for drive in list(self.pool.drives) if self.pool else []:
            if drive is None:   # gone, its place stays: the index names the drive
                seen.append(None)
                continue
            with Job.lock:  # nor does it start a dd while the drive is asked, that would find the device busy
                self._poll(drive)
                self._lookAt(drive)
                seen.append(self._describe(drive))
        return seen

    def _drive(self, index: int) -> TapeDrive | None:
        "The drive at this index of `/host/drives`; it keeps it while tbkd runs. None if there is none, or it is gone."
        self._seen()        # the drives are known once a heartbeat has looked
        drives: List[TapeDrive | None] = list(self.pool.drives) if self.pool else []
        return drives[index] if 0 <= index < len(drives) else None

    def _noDrive(self, index: int) -> Response:
        return self._answer(self._text(404, "No such drive: " + str(index)))

    @staticmethod
    def _orders(drive: TapeDrive, released: bool = True) -> str:
        """
        Why the drive takes no step now, "" if it does: it is released (the operator works with it, it is not even
        asked), or a step would wait behind its job, long after it was asked. `released=False` leaves the first out.
        """
        if released and drive.released:
            return "the drive is released: reserve takes it back"
        return "the drive has orders" if Job.Occupied(drive.id) else ""

    def _running(self, drive: TapeDrive) -> str:
        "Why the drive takes no new request now, \"\" if it does: its job still runs (a check after the tape steps), `job` would lose it."
        last: Tuple[str, ReadJob | WriteJob | FormatJob | BlockSizeBenchmark] | None = self.requests.get(drive.id)
        return "the job of the drive is still running" if last is not None and last[1].state == "RUNNING" else ""

    def _looked(self, drive: TapeDrive) -> Tuple[str, ReadJob | None]:
        "The look at the TOC that a write continues, or why there is none: the drive takes the request, the look is of this tape and found a TOC."
        refusal: str = self._orders(drive) or self._running(drive)
        look: ReadJob | None = self.looks.get(drive.id)
        if not refusal and (look is None or look.tape is not drive.tape):
            refusal = "the leading TOC of this tape is not read yet: the heartbeat reads it, or toc"
        elif not refusal and look.ended:
            refusal = "the look at the leading TOC was " + look.ended.lower() + ": toc reads it again"
        elif not refusal and look.state != "OPEN":
            refusal = ((look.messages or ["the leading TOC was not read"])[0] +
                       ". Change the tape, or format it (this destroys what is on it)")
        return (refusal, None) if refusal else ("", look)

    def _lookAt(self, drive: TapeDrive) -> None:
        "The heartbeat reads the TOC of a tape it has not looked at yet, once, however it goes. A write or restore continues that look."
        look: ReadJob | None = self.looks.get(drive.id)
        if self._orders(drive) or self._running(drive) or (look is not None and look.tape is drive.tape):
            return
        if drive.tape.state not in {E_Tape.ONLINE, E_Tape.WRITE_PROTECT}:
            return
        job: ReadJob = ReadJob(drive, tocDir=self.tocDir)
        try:
            job.look()
            self.looks[drive.id] = job
        except (ValueError, JobBusy):       # not usable after all, or a look runs: the next beat asks again
            pass

    @staticmethod
    def _wrongBody(body: dict | None, fields: Dict[str, type], required: str = "") -> str:
        """
        What is wrong with the JSON of a request, "" if nothing: an object of these fields only (a misspelt passphrase
        would write the tape plain), the required field if there is one, each field of its type; for an Enum one of its
        names, in any case; an int a whole number above 0, a list a non-empty one of them. null is a field not given.
        """
        if not isinstance(body, dict):
            return "the body is no JSON object"
        unknown: List[str] = sorted(set(body) - set(fields))
        if unknown:
            return "unknown field" + ("s " if len(unknown) > 1 else " ") + ", ".join(unknown)
        if required and not body.get(required):
            return "no " + required
        for name, kind in fields.items():
            value = body.get(name)
            if value is None:
                continue
            if issubclass(kind, Enum):
                if not isinstance(value, str) or value.upper() not in kind.__members__:
                    return name + " must be one of " + ", ".join(kind.__members__)
            elif kind is int:
                if type(value) is not int or value < 1:     # bool is no int
                    return name + " must be a whole number above 0"
            elif kind is list:
                if type(value) is not list or not value or any(type(v) is not int or v < 1 for v in value):
                    return name + " must be a list of whole numbers above 0"
            elif type(value) is not kind:       # bool is no int, and no string either
                return name + " must be " + ("true or false" if kind is bool else "a string")
        return ""

    @staticmethod
    def _tapeNow(drive: TapeDrive) -> E_Tape:
        "What the idle drive says is in it now."
        drive.refresh()
        drive.refreshTape(reread=False)
        return drive.tape.state

    def _queued(self, step: str, refusal: str) -> Response:
        if refusal:
            return self._answer(self._text(409, step + " refused: " + self._clause(refusal)))
        return self._answer(self._text(202, step + " queued"))

    @staticmethod
    def _clause(reason: str) -> str:
        """
        A reason as it follows "refused: ", whichever module gave it: without an `[ERROR]` tag, lower case unless it
        begins with a name (TOC, a path).
        """
        reason = reason.removeprefix("[ERROR]").strip()
        if len(reason) > 1 and reason[0].isupper() and not reason[1].isupper():
            reason = reason[0].lower() + reason[1:]
        return reason

    def _poll(self, drive: TapeDrive) -> None:
        try:
            drive.poll()
            self._silent.discard(drive.path)
        except Exception as ex:
            if drive.path not in self._silent:      # once, not with every beat
                self._silent.add(drive.path)
                Log.get("TAPE").error(LogEntry("ASK", drive.path, state="FAILED", details=(f"{type(ex).__name__}: {ex}",)),
                                      exc_info=True)

    def _describe(self, drive: TapeDrive) -> dict:
        "The drive, and what the look at the TOC of its tape found: `toc` is null until there is a look of this tape."
        try:
            data: dict = drive._asdict()
            look: ReadJob | None = self.looks.get(drive.id)
            data["toc"] = None if look is None or look.tape is not drive.tape else {
                "state": look.state, "fingerprint": look.fingerprint, "header": look.header, "messages": look._asdict()["messages"]}
            return data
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
