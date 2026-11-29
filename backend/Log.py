import atexit
import json
import logging
import logging.handlers
import os
import queue
import sys
import time
import urllib.request
from typing import Dict, Optional, TextIO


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

    With `TBKD_LOGD=http://127.0.0.1:5534/log` (or `remote` of `Log.setup`) every entry is also sent to the log service
    (`logd.py`). A thread does that, so a slow or missing service never stops the program; what it cannot send is dropped.

    | `Log.`                | Description                                                  |
    |-----------------------|--------------------------------------------------------------|
    | `Log.DOMAINS`         | the domains, an entry always belongs to one of them          |
    | `Log.get(domain)`     | the logger of a domain, `ValueError` if there is none        |
    | `Log.setup(spec)`     | sets handlers and levels, call once from `main()`            |
    | `Log.parse(spec)`     | "TAPE=DEBUG,REST=WARNING" -> {"TAPE": 10, "REST": 30}        |
    """

    DOMAINS = ("REST", "TAPE", "JOB", "TOC", "SCHED")
    LEVELS: Dict[str, int] = {"DEBUG": logging.DEBUG, "INFO": logging.INFO, "WARNING": logging.WARNING,
                              "ERROR": logging.ERROR, "CRITICAL": logging.CRITICAL}
    PRIORITY: Dict[int, int] = {logging.DEBUG: 7, logging.INFO: 6, logging.WARNING: 4, logging.ERROR: 3, logging.CRITICAL: 2}
    ROOT = "tbkd"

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
    def setup(spec: Optional[str] = None, stream: Optional[TextIO] = None, journal: Optional[bool] = None,
              remote: Optional[str] = None) -> None:
        "`spec` defaults to `TBKD_LOG`, `stream` to stderr, `journal` to whether `JOURNAL_STREAM` is set, `remote` to `TBKD_LOGD`"
        levels = Log.parse(os.environ.get("TBKD_LOG", "") if spec is None else spec)
        url: str = os.environ.get("TBKD_LOGD", "") if remote is None else remote
        global _sender
        if _sender is not None:
            _sender.stop()          # what is still on its way is sent first
            _sender = None
        root = logging.getLogger(Log.ROOT)
        for old in list(root.handlers):
            root.removeHandler(old)
        handler = logging.StreamHandler(stream or sys.stderr)
        handler.setFormatter(_Formatter("JOURNAL_STREAM" in os.environ if journal is None else journal))
        root.addHandler(handler)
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


class _Remote(logging.Handler):

    "Sends an entry to the log service, one request each. Nothing that goes wrong here is reported, it would be an entry again."

    TIMEOUT = 2.0

    def __init__(self, url: str) -> None:
        super().__init__()
        self.url = url

    def emit(self, record: logging.LogRecord) -> None:
        try:
            body: bytes = json.dumps({"domain": record.name.rsplit(".", 1)[-1], "level": record.levelname, "message": record.getMessage()}).encode()
            urllib.request.urlopen(urllib.request.Request(self.url, body, method="POST"), timeout=self.TIMEOUT).close()
        except Exception:
            pass


class _Formatter(logging.Formatter):

    def __init__(self, journal: bool) -> None:
        super().__init__()
        self.journal = journal

    def format(self, record: logging.LogRecord) -> str:
        domain = record.name.rsplit(".", 1)[-1]
        text = record.getMessage()
        if record.exc_info:
            text += "\n" + self.formatException(record.exc_info)
        if self.journal:
            prefix = f"<{Log.PRIORITY.get(record.levelno, 6)}>{domain:<5} "
        else:
            when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(record.created)) + f".{int(record.msecs):03d}"
            prefix = f"{when} {record.levelname:<7} {domain:<5} "
        return "\n".join(prefix + line for line in text.splitlines() or [""])
