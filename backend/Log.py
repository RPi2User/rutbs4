import atexit
import itertools
import json
import logging
import logging.handlers
import os
import queue
import sys
import time
import urllib.request
from collections import deque
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime
from typing import Any, Deque, Dict, List, Optional, TextIO, Tuple


@dataclass(frozen=True)
class JobRef:

    "the step of a job an entry is about"

    id: str         # of the Entry, as in `/host/jobs`
    drive: str      # id of the drive of the request, "" if none
    kind: str       # TAPE, CPU (CPU and disk work) or SYS (an urgent system command)


@dataclass(frozen=True)
class LogEntry:

    """
    #### === LOGENTRY =========================================================

    What happened, as fields: `Log.get("TAPE").info(LogEntry("RESERVE", drive, state="COMPLETED"))`. Nobody has to cut a text
    apart, the text of a line is made from the fields (`str()`). Domain, level, time and number come from the logger.

    | Var               | Description                                                                            |
    |-------------------|----------------------------------------------------------------------------------------|
    | `self.action`     | what is done, one word: `WRITE`, `REWIND`, `RESERVE`, `GET`, `CHANGE`                  |
    | `self.affects`    | what it concerns: a file, a drive, a path, a runlist                                   |
    | `self.event`      | `QUEUE`, `START`, `END` or `THEN`, steps of a job only                                 |
    | `self.state`      | how it is: `RUNNING`, `COMPLETED`, `FAILED`, `KILLED`, `REFUSED`, ...                  |
    | `self.elapsed_ms` | how long it took, `None` if that is not known                                          |
    | `self.change`     | `(from, to)` of a change of state, in JSON `{"from": ..., "to": ...}`                  |
    | `self.job`        | `JobRef` of a step of a job                                                            |
    | `self.status`     | HTTP status of a request                                                               |
    | `self.exit_code`  | of what went wrong                                                                     |
    | `self.details`    | why, one text each                                                                     |
    | `self.stderr`     | the last line of STDERR of what failed                                                 |
    | `self.traceback`  | of an exception                                                                        |

    The text is two columns, what happened and what it concerns, and below the second what went wrong:

        END   TAPE FAILED       0.5s WRITE f.bin
                                     exit code 1
                                     STDERR: dd: error writing '/dev/nst0': Input/output error
    """

    action: str
    affects: str = ""
    event: str = ""
    state: str = ""
    elapsed_ms: Optional[int] = None
    change: Optional[Tuple[str, str]] = None
    job: Optional[JobRef] = None
    status: Optional[int] = None
    exit_code: Optional[int] = None
    details: Tuple[str, ...] = ()
    stderr: str = ""
    traceback: str = ""

    WIDTH = 28      # of the first column, a space follows

    def __str__(self) -> str:
        what, whom = self._columns()
        lines: List[str] = f"{what:<{self.WIDTH}} {whom}".rstrip().splitlines()
        if self.exit_code is not None:
            lines.append(f"exit code {self.exit_code}")
        for text in self.details:
            lines.extend(text.splitlines())
        if self.stderr:
            lines.extend(f"STDERR: {self.stderr}".splitlines())
        lines.extend(self.traceback.splitlines())
        return ("\n" + " " * (self.WIDTH + 1)).join(lines)

    def _columns(self) -> Tuple[str, str]:
        if self.job is not None:        # the action stands next to what it affects: the columns are those of the step
            ended: str = ""
            if self.event not in ("QUEUE", "START"):
                time_: str = "" if self.elapsed_ms is None else "%.1fs" % (self.elapsed_ms / 1000)
                ended = self.state.ljust(9) + time_.rjust(8)
            return f"{self.event:<5} {self.job.kind:<4} {ended}", f"{self.action} {self.affects}".strip()
        if self.change is not None:
            what: str = " -> ".join(self.change)
            return what if self.action == "CHANGE" else f"{self.action} {what}", self.affects
        if self.status is not None:
            took: str = "" if self.elapsed_ms is None else f" ({self.elapsed_ms} ms)"
            return f"{self.action} -> {self.status}{took}", self.affects
        return f"{self.action} {self.state}".strip(), self.affects

    def _asdict(self) -> dict:
        "the fields that say something, ready for JSON"
        out: dict = {}
        for field in fields(self):
            value: Any = getattr(self, field.name)
            if value is None or value == "" or value == ():
                continue
            if field.name == "change":
                value = {"from": value[0], "to": value[1]}
            elif field.name == "job":
                value = asdict(value)
            elif field.name == "details":
                value = list(value)
            out[field.name] = value
        return out

    @staticmethod
    def of(data: dict) -> "LogEntry":
        "from what `_asdict()` made, other keys are ignored; ValueError if it is no entry"
        types: Dict[str, type] = {"action": str, "affects": str, "event": str, "state": str, "elapsed_ms": int, "change": dict,
                                  "job": dict, "status": int, "exit_code": int, "details": list, "stderr": str, "traceback": str}
        values: Dict[str, Any] = {}
        for key, kind in types.items():
            value: Any = data.get(key)
            if value is None:
                continue
            if not isinstance(value, kind):
                raise ValueError(f"{key} is not of type {kind.__name__}")
            values[key] = value
        if not values.get("action"):
            raise ValueError("action is missing")
        try:
            if "change" in values:
                values["change"] = (str(values["change"]["from"]), str(values["change"]["to"]))
            if "job" in values:
                values["job"] = JobRef(**{key: str(values["job"][key]) for key in ("id", "drive", "kind")})
        except KeyError as ex:
            raise ValueError(f"{ex} is missing") from ex
        if "details" in values:
            values["details"] = tuple(str(text) for text in values["details"])
        return LogEntry(**values)

    @staticmethod
    def _from(record: logging.LogRecord) -> "LogEntry":
        "the entry of a record; a plain text (a library, Flask) is a `MESSAGE`, the traceback of an exception belongs to it"
        entry: LogEntry = record.msg if isinstance(record.msg, LogEntry) else LogEntry("MESSAGE", details=(record.getMessage(),))
        if record.exc_info:
            entry = replace(entry, traceback=logging.Formatter().formatException(record.exc_info))
        return entry


class Log:

    """
    #### === LOG ==============================================================

    One logger per domain, all written to stderr. What is logged is a `LogEntry`. Under systemd (`JOURNAL_STREAM` is set) a
    line is `<priority>DOMAIN text`: journald adds the time, `journalctl -p err` works. In a terminal the line gets the
    time and the level in front. An entry with several lines becomes several lines, each with its prefix.

        <6>TAPE  NO_TAPE -> ONLINE            /dev/nst0
        2026-11-29 14:02:31.482 INFO  TAPE  NO_TAPE -> ONLINE            /dev/nst0

    The level of a domain is set in `TBKD_LOG` (or the `spec` of `Log.setup`), the rest stays INFO:

        TBKD_LOG=TAPE=DEBUG,REST=WARNING

    In a terminal (not a file, not the journal, not with `NO_COLOR` set) the level is coloured, `TAPE` and `CPU` of a job have
    colours of their own and the way something ended is green (COMPLETED), red (FAILED) or yellow (KILLED, REFUSED).

    The newest `Log.KEPT` entries stay in memory as well, `Log.entries()` returns them as dicts (the REST API reads them):
    `number`, `time`, `domain`, `level` and the fields of the `LogEntry`. The numbers go up by one and start at the time in
    ms, so they go on growing after a restart.

    With `TBKD_LOGD=http://127.0.0.1:5534/log` (or `remote` of `Log.setup`) every entry is also sent to the log service
    (`logd.py`). A thread does that, so a slow or missing service never stops the program; what it cannot send is dropped.

    | `Log.`                | Description                                                  |
    |-----------------------|--------------------------------------------------------------|
    | `Log.DOMAINS`         | the domains, an entry always belongs to one of them          |
    | `Log.get(domain)`     | the logger of a domain, `ValueError` if there is none        |
    | `Log.setup(spec)`     | sets handlers and levels, call once from `main()`            |
    | `Log.parse(spec)`     | "TAPE=DEBUG,REST=WARNING" -> {"TAPE": 10, "REST": 30}        |
    | `Log.entries(after)`  | the kept entries with a number above `after`, oldest first   |
    """

    DOMAINS = ("REST", "TAPE", "JOB", "TOC", "SCHED")
    LEVELS: Dict[str, int] = {"DEBUG": logging.DEBUG, "INFO": logging.INFO, "WARNING": logging.WARNING,
                              "ERROR": logging.ERROR, "CRITICAL": logging.CRITICAL}
    PRIORITY: Dict[int, int] = {logging.DEBUG: 7, logging.INFO: 6, logging.WARNING: 4, logging.ERROR: 3, logging.CRITICAL: 2}
    ROOT = "tbkd"
    KEPT = 10000

    @staticmethod
    def get(domain: str) -> logging.Logger:
        if domain not in Log.DOMAINS:
            raise ValueError(f"Unknown log domain {domain!r}, known: {', '.join(Log.DOMAINS)}")
        return logging.getLogger(f"{Log.ROOT}.{domain}")

    @staticmethod
    def parse(spec: str) -> Dict[str, int]:
        levels: Dict[str, int] = {}
        for part in filter(None, (p.strip() for p in spec.split(","))):
            domain, _, level = part.partition("=")
            if domain not in Log.DOMAINS:
                raise ValueError(f"Unknown log domain {domain!r} in {spec!r}, known: {', '.join(Log.DOMAINS)}")
            if level.upper() not in Log.LEVELS:
                raise ValueError(f"Unknown log level {level!r} in {spec!r}, known: {', '.join(Log.LEVELS)}")
            levels[domain] = Log.LEVELS[level.upper()]
        return levels

    @staticmethod
    def entries(after: int = 0) -> List[dict]:
        "`number`, `time`, `domain`, `level` and what `LogEntry._asdict()` says of each; empty before `setup()`"
        return [] if _memory is None else _memory.after(after)

    @staticmethod
    def setup(spec: Optional[str] = None, stream: Optional[TextIO] = None, journal: Optional[bool] = None,
              remote: Optional[str] = None, color: Optional[bool] = None) -> None:
        """
        `spec` defaults to `TBKD_LOG`, `stream` to stderr, `journal` to whether `JOURNAL_STREAM` is set, `remote` to `TBKD_LOGD`,
        `color` to whether the stream is a terminal (and `NO_COLOR` is not set); the journal is never coloured
        """
        levels = Log.parse(os.environ.get("TBKD_LOG", "") if spec is None else spec)
        url: str = os.environ.get("TBKD_LOGD", "") if remote is None else remote
        global _sender, _memory
        if _sender is not None:
            _sender.stop()          # what is still on its way is sent first
            _sender = None
        root = logging.getLogger(Log.ROOT)
        for old in list(root.handlers):
            root.removeHandler(old)
        handler = logging.StreamHandler(stream or sys.stderr)
        journal = "JOURNAL_STREAM" in os.environ if journal is None else journal
        if color is None:
            color = handler.stream.isatty() and "NO_COLOR" not in os.environ
        handler.setFormatter(_Formatter(journal, color and not journal))
        root.addHandler(handler)
        _memory = _Memory(Log.KEPT)
        root.addHandler(_memory)
        if url:
            waiting: queue.SimpleQueue = queue.SimpleQueue()
            root.addHandler(_Queue(waiting))
            _sender = logging.handlers.QueueListener(waiting, _Remote(url))
            _sender.start()
        root.propagate = False
        root.setLevel(logging.DEBUG)
        for domain in Log.DOMAINS:
            Log.get(domain).setLevel(levels.get(domain, logging.INFO))


_sender: Optional[logging.handlers.QueueListener] = None
atexit.register(lambda: _sender.stop() if _sender is not None else None)


class _Memory(logging.Handler):

    "Keeps the newest entries as dicts: no prefix, no colour."

    def __init__(self, size: int) -> None:
        super().__init__()
        self.kept: Deque[dict] = deque(maxlen=size)
        self.numbers = itertools.count(time.time_ns() // 1_000_000)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            entry: dict = LogEntry._from(record)._asdict()
            self.kept.append({"number": next(self.numbers),
                              "time": datetime.fromtimestamp(record.created).astimezone().isoformat(timespec="milliseconds"),
                              "domain": record.name.rsplit(".", 1)[-1], "level": record.levelname, **entry})
        except Exception:
            self.handleError(record)

    def after(self, number: int) -> List[dict]:
        with self.lock:     # type: ignore      # the lock `handle()` holds around `emit()`
            return [dict(entry) for entry in self.kept if entry["number"] > number]


_memory: Optional[_Memory] = None


class _Queue(logging.handlers.QueueHandler):

    "hands the record on as it is: the usual one turns the entry into its text, and the thread is in this process"

    def prepare(self, record: logging.LogRecord) -> logging.LogRecord:
        return record


class _Remote(logging.Handler):

    "Sends an entry to the log service, one request each. Nothing that goes wrong here is reported, it would be an entry again."

    TIMEOUT = 2.0

    def __init__(self, url: str) -> None:
        super().__init__()
        self.url = url

    def emit(self, record: logging.LogRecord) -> None:
        try:
            body: bytes = json.dumps({"domain": record.name.rsplit(".", 1)[-1], "level": record.levelname,
                                      **LogEntry._from(record)._asdict()}).encode()
            urllib.request.urlopen(urllib.request.Request(self.url, body, method="POST"), timeout=self.TIMEOUT).close()
        except Exception:
            pass


class _Formatter(logging.Formatter):

    PAINT: Dict[str, str] = {"TAPE": "1;36", "CPU": "1;35", "SYS": "2", "COMPLETED": "1;32", "FAILED": "1;31", "KILLED": "1;33",
                             "REFUSED": "1;33", "DEBUG": "2", "WARNING": "33", "ERROR": "1;31", "CRITICAL": "1;31"}

    def __init__(self, journal: bool, color: bool = False) -> None:
        super().__init__()
        self.journal = journal
        self.color = color

    def paint(self, word: str, text: str) -> str:
        "the first `word` in `text` with colour, the rest as it is"
        return text.replace(word, "\033[" + self.PAINT[word] + "m" + word + "\033[0m", 1) if self.color and word in self.PAINT else text

    def format(self, record: logging.LogRecord) -> str:
        domain = record.name.rsplit(".", 1)[-1]
        entry: LogEntry = LogEntry._from(record)
        text: str = str(entry)
        if entry.job is not None:
            text = self.paint(entry.job.kind, text)
        text = self.paint(entry.state, text)
        if self.journal:
            prefix = f"<{Log.PRIORITY.get(record.levelno, 6)}>{domain:<5} "
        else:
            when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(record.created)) + f".{int(record.msecs):03d}"
            prefix = f"{when} {self.paint(record.levelname, record.levelname.ljust(7))} {domain:<5} "
        return "\n".join(prefix + line for line in text.splitlines() or [""])
