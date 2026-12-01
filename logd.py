#!/usr/bin/env python3
"""
A small service that receives log entries and writes them with `Log` (stderr, so journald under systemd).

    python3 logd.py --port 5534

One entry per request, `domain` and `message` are needed, `level` is INFO if left out, `job` is optional (see `Log`):

    curl -X POST http://127.0.0.1:5534/log -d '{"domain": "TAPE", "level": "ERROR", "message": "nst0: write failed"}'

The answer is 204, or 400 with the reason. An entry below the level of its domain (`TBKD_LOG`) is accepted and dropped.
It listens on 127.0.0.1 only, there is no login: `--host 0.0.0.0` makes it open to the network.
"""
import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional, Tuple

from backend.Log import Log

MAX_BODY = 65536


def accept(body: bytes) -> Optional[str]:
    "writes the entry; None if it was good, else the reason it was refused"
    try:
        entry: Any = json.loads(body)
    except ValueError:
        return "the body is no JSON"
    if not isinstance(entry, dict):
        return "the body is no JSON object"
    domain, level, message = entry.get("domain"), str(entry.get("level", "INFO")).upper(), entry.get("message")
    if domain not in Log.DOMAINS:
        return f"unknown domain, known: {', '.join(Log.DOMAINS)}"
    if level not in Log.LEVELS:
        return f"unknown level, known: {', '.join(Log.LEVELS)}"
    if not isinstance(message, str):
        return "message is missing or no text"
    job: Any = entry.get("job")
    if job is not None and not isinstance(job, dict):
        return "job is no JSON object"
    Log.get(domain).log(Log.LEVELS[level], "%s", message, extra={} if job is None else {"job": job})
    return None


class Handler(BaseHTTPRequestHandler):

    def do_POST(self) -> None:
        if self.path != "/log":
            return self.reply(404, "only POST /log")
        size = int(self.headers.get("Content-Length") or 0)
        if size > MAX_BODY:
            return self.reply(413, f"more than {MAX_BODY} bytes")
        reason = accept(self.rfile.read(size))
        self.reply(204 if reason is None else 400, reason or "")

    def reply(self, code: int, text: str) -> None:
        self.send_response(code)
        self.send_header("Content-Length", str(len(text.encode())) if code != 204 else "0")
        self.end_headers()
        if code != 204:
            self.wfile.write(text.encode())

    def log_message(self, format: str, *args: Any) -> None:
        pass        # the requests are not log entries; the entries are the log


def main() -> None:
    parser = argparse.ArgumentParser(description="Receive log entries and write them to stderr / the journal")
    parser.add_argument("--host", default="127.0.0.1", help="address to listen on (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=5534, help="port (default 5534)")
    args = parser.parse_args()
    Log.setup()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    Log.get("REST").info("logd listens on %s:%d", *server.server_address[:2])
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
