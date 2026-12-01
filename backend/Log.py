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
from datetime import datetime
from typing import Deque, Dict, List, Optional, TextIO


class Log:

    """
    #### === LOG ==============================================================

    One logger per domain, all written to stderr. Under systemd (`JOURNAL_STREAM` is set) a line is
    `<priority>DOMAIN message`: journald adds the time, `journalctl -p err` works. In a terminal the line gets the
    time and the level in front. A message with several lines becomes several lines, each with its prefix.

        <6>TAPE  nst0: eject requested
        2026-11-29 14:02:31.482 INFO  TAPE  nst0: eject requested

    The level of a domain is set in `TBKD_LOG` (or the `spec` of `Log.setup`), the rest stays INFO:

        TBKD_LOG=TAPE=DEBUG,REST=WARNING

    An entry of a job carries its fields in `extra={"job": {...}}`, the message is the name of the step (see `Job.journal`).
    The text lines are made from the fields: columns, and what went wrong on lines of its own, indented under the name.

        JOB   END   TAPE FAILED       0.5s WRITE f.bin
        JOB                                exit code 1
        JOB                                STDERR: dd: error writing '/dev/nst0': Input/output error

    In a terminal (not a file, not the journal, not with `NO_COLOR` set) the level is coloured, `TAPE` and `CPU` of a job have
    colours of their own and the way a step ended is green (COMPLETED), red (FAILED) or yellow (KILLED). A caller paints
    such a word in its message with `extra={"result": "COMPLETED"}`.

    The newest `Log.KEPT` entries stay in memory as well, `Log.entries()` returns them as dicts (the REST API reads them):
    `number`, `time`, `domain`, `level`, `message`, and `job` if the entry belongs to a step of a job. The numbers go up by
    one and start at the time in ms, so they go on growing after a restart.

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
        "`number`, `time`, `domain`, `level`, `message` and maybe `job` of each; empty before `setup()`"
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
            root.addHandler(logging.handlers.QueueHandler(waiting))
            _sender = logging.handlers.QueueListener(waiting, _Remote(url))
            _sender.start()
        root.propagate = False
        root.setLevel(logging.DEBUG)
        for domain in Log.DOMAINS:
            Log.get(domain).setLevel(levels.get(domain, logging.INFO))


_sender: Optional[logging.handlers.QueueListener] = None
atexit.register(lambda: _sender.stop() if _sender is not None else None)


class _Memory(logging.Handler):

    "Keeps the newest entries, as they are: no prefix, no colour, a traceback is part of the message."

    def __init__(self, size: int) -> None:
        super().__init__()
        self.kept: Deque[dict] = deque(maxlen=size)
        self.numbers = itertools.count(time.time_ns() // 1_000_000)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text: str = record.getMessage()
            if record.exc_info:
                text += "\n" + logging.Formatter().formatException(record.exc_info)
            entry: dict = {"number": next(self.numbers),
                           "time": datetime.fromtimestamp(record.created).astimezone().isoformat(timespec="milliseconds"),
                           "domain": record.name.rsplit(".", 1)[-1], "level": record.levelname, "message": text}
            if hasattr(record, "job"):
                entry["job"] = record.job
            self.kept.append(entry)
        except Exception:
            self.handleError(record)

    def after(self, number: int) -> List[dict]:
        with self.lock:     # type: ignore      # the lock `handle()` holds around `emit()`
            return [dict(entry) for entry in self.kept if entry["number"] > number]


_memory: Optional[_Memory] = None


class _Remote(logging.Handler):

    "Sends an entry to the log service, one request each. Nothing that goes wrong here is reported, it would be an entry again."

    TIMEOUT = 2.0

    def __init__(self, url: str) -> None:
        super().__init__()
        self.url = url

    def emit(self, record: logging.LogRecord) -> None:
        try:
            entry: dict = {"domain": record.name.rsplit(".", 1)[-1], "level": record.levelname, "message": record.getMessage()}
            if hasattr(record, "job"):
                entry["job"] = record.job
            body: bytes = json.dumps(entry).encode()
            urllib.request.urlopen(urllib.request.Request(self.url, body, method="POST"), timeout=self.TIMEOUT).close()
        except Exception:
            pass


class _Formatter(logging.Formatter):

    PAINT: Dict[str, str] = {"TAPE": "1;36", "CPU": "1;35", "SYS": "2", "COMPLETED": "1;32", "FAILED": "1;31", "KILLED": "1;33",
                             "DEBUG": "2", "WARNING": "33", "ERROR": "1;31", "CRITICAL": "1;31"}

    INDENT = " " * 29          # the column of the name of a step: START/END, kind, state and time are left of it

    def __init__(self, journal: bool, color: bool = False) -> None:
        super().__init__()
        self.journal = journal
        self.color = color

    def paint(self, word: str, text: str) -> str:
        "the first `word` in `text` with colour, the rest as it is"
        return text.replace(word, "\033[" + self.PAINT[word] + "m" + word + "\033[0m", 1) if self.color and word in self.PAINT else text

    def step(self, job: dict, name: str) -> str:
        "an entry of a job as text: the columns, the name, and under the name what went wrong"
        event, kind, state = (str(job.get(key) or "") for key in ("event", "kind", "state"))
        ms = job.get("elapsed_ms")
        ended: str = "" if event == "START" else state.ljust(9) + ("%.1fs" % (ms / 1000) if isinstance(ms, (int, float)) else "").rjust(8)
        head: str = f"{event:<5} {kind:<4} {ended:<17} "
        head = self.paint(state, self.paint(kind, head)) if ended else self.paint(kind, head)
        lines: List[str] = name.splitlines() or [""]
        if job.get("exit_code") is not None:
            lines.append(f"exit code {job['exit_code']}")
        for error in job.get("errors") or []:
            lines.extend(str(error).splitlines())
        if job.get("stderr"):
            lines.extend(f"STDERR: {job['stderr']}".splitlines())
        return head + ("\n" + self.INDENT).join(lines)

    def format(self, record: logging.LogRecord) -> str:
        domain = record.name.rsplit(".", 1)[-1]
        text = record.getMessage()
        job = getattr(record, "job", None)
        text = self.step(job, text) if job is not None else self.paint(getattr(record, "result", ""), text)
        if record.exc_info:
            text += "\n" + self.formatException(record.exc_info)
        if self.journal:
            prefix = f"<{Log.PRIORITY.get(record.levelno, 6)}>{domain:<5} "
        else:
            when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(record.created)) + f".{int(record.msecs):03d}"
            prefix = f"{when} {self.paint(record.levelname, record.levelname.ljust(7))} {domain:<5} "
        return "\n".join(prefix + line for line in text.splitlines() or [""])
