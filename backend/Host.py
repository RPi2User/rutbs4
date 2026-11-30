import json
import os
import socket
import time
from datetime import datetime
from typing import Callable, List

import psutil  # type: ignore

from backend.Job import Job
from backend.Log import Log
from backend.Mount import Mount
from backend.Response import Response
from backend.TD_Pool import TD_Pool
from backend.Version import Version


class Host:

    """
    #### === HOST =============================================================

    The logic behind the REST API. Every request ends up here, every public method answers with a `Response`
    that the REST server hands out as it is. The last one is kept in `response`, except those of `heartbeat()` (polled all the
    time), `status()` (it holds the last one, it would grow with every call) and `log()` (big).

    The drives are found by `start()` and looked for again whenever somebody asks for them; whoever finds a drive reserves it
    (see `TD_Pool`). Nothing else touches a drive here: what is told about the tape is what was known when it was last asked.

    `Host(machine_id=..., pool=...)`: the file with the fingerprint of the host, and what finds the drives (the tests hand in fakes).

    | `Host.`                 | Description                                                                             |
    |-------------------------|-----------------------------------------------------------------------------------------|
    | `response`              | the last answer, status 0 before the first                                              |
    | `start()`               | finds the drives, call once when the server starts                                      |
    | `greeter()`             | 200, `Host.GREETING` as text                                                            |
    | `heartbeat()`           | 200, empty                                                                              |
    | `status()`              | 200, `_asdict()` as JSON: the host, its load and its drives                             |
    | `drives()`              | 200, `timestamp`, `tape_drives` and the `messages` of the search; 204 if there is none  |
    | `mounts()`              | 200, `timestamp` and `mounts` (`Mount`, bytes), without tmpfs, devtmpfs and efivarfs    |
    | `version()`             | 200, `Version._asdict()` as JSON                                                        |
    | `setThreadlimit(count)` | 200, sets `Job.limit`; 400 if `count` is not between 1 and the threads of the host      |
    | `debug()`               | 418, nothing to debug; with `Host.DEBUG` 400, the place to try something out            |
    | `log(after)`            | 200, `Log.entries()` with a number above `after` as JSON; 400 if `after` is no number   |
    """

    DEBUG: bool = False
    GREETING: str = "THIS IS A TBKD BACKEND!"
    MACHINE_ID: str = "/etc/machine-id"
    HIDDEN_FILESYSTEMS = ("tmpfs", "devtmpfs", "efivarfs")

    def __init__(self, machine_id: str = MACHINE_ID, pool: Callable[[], TD_Pool] = TD_Pool) -> None:
        self.response: Response = Response(response="", mimetype="text/plain", status=0)
        self.uuid: str = self._read(machine_id)
        self.pool: TD_Pool | None = None
        self._newPool: Callable[[], TD_Pool] = pool

    def start(self) -> None:
        with Job.lock:
            self._gather()

    def _asdict(self) -> dict:
        return {
            "timestamp": self._now(),
            "hostname": socket.gethostname(),
            "host_uuid": self.uuid,
            "ip_addr": self._address(),
            "uptime": int(time.time() - psutil.boot_time()),
            "cpu_by_core": psutil.cpu_percent(interval=0.1, percpu=True),     # measured now: without the interval it needs an earlier call
            "thread_count": Job.DEFAULT_THREADLIMIT,
            "thread_limit": Job.limit,
            "mem": psutil.virtual_memory()._asdict(),
            "load": list(os.getloadavg()),
            "tape_drives": self._tapeDrives(),
            "last_response": self.response._asdict(),
        }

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
        drives: List[dict] = self._tapeDrives()
        if not drives:
            return self._answer(self._text(204, ""))
        return self._answer(self._json({"timestamp": self._now(), "tape_drives": drives, "messages": self.pool.messages}))    # type: ignore

    def mounts(self) -> Response:
        mounts: List[dict] = [m._asdict() for m in Mount.list() if m.fstype not in Host.HIDDEN_FILESYSTEMS]
        return self._answer(self._json({"timestamp": self._now(), "mounts": mounts}))

    def setThreadlimit(self, count: int) -> Response:
        threads: int = Job.DEFAULT_THREADLIMIT
        if not 1 <= count <= threads:
            return self._answer(self._text(400, f"ThreadLimit out of range, 1 to {threads}! Currently: {Job.limit}"))
        Log.get("REST").info("thread limit %d -> %d", Job.limit, count)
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

    def _gather(self) -> None:
        if self.pool is None:
            self.pool = self._newPool()     # looks for the drives itself
        else:
            self.pool.gatherDrives()

    def _tapeDrives(self) -> List[dict]:
        with Job.lock:      # one request at a time looks for drives, and the scheduler does not change them meanwhile
            self._gather()
            return [drive._asdict() for drive in self.pool.drives]     # type: ignore

    @staticmethod
    def _read(path: str) -> str:
        try:
            with open(path) as f:
                return f.read().strip()
        except OSError as ex:
            Log.get("REST").warning("the host has no fingerprint: %s", ex)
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
