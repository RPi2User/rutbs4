#!/usr/bin/env python3
"""
tbkd, the backend: a REST server on port 5533 (Swagger at /apidocs/), no login, no HTTPS. It reserves the drives
while it runs. See docs/tbkd.md.

    python3 tbkd.py [--toc-dir DIR]
"""
import argparse
import logging
import os
import time

from flasgger import Swagger  # type: ignore
from flask import Flask, g, request
from flask.wrappers import Response as FlaskResponse
from werkzeug.serving import make_server

from backend.Host import Host
from backend.Job import Job
from backend.Log import Log, LogEntry
from backend.Response import Response
from backend.Version import Version

ADDRESS = "0.0.0.0"
PORT = 5533

host = Host()       # the only global state: every request is answered by it
app = Flask(__name__)
app.logger = Log.get("REST")        # an exception of a request is logged like everything else
swagger = Swagger(app, template={
    "info": {"title": Version.NAME, "version": Version.text(), "description": "REST API of the tape backend"},
    "parameters": {"drive": {"name": "drive", "in": "path", "type": "integer", "minimum": 0, "required": True,     # every path of one drive
                             "description": "the index of the drive in /host/drives; it keeps it while tbkd runs"}}})


@app.before_request
def start_clock() -> None:
    g.start = time.monotonic()


@app.after_request
def log_request(response: FlaskResponse) -> FlaskResponse:     # also the 404 and 500 that Flask makes itself
    if response.status_code >= 500:
        level = logging.ERROR
    elif request.method in ("GET", "HEAD", "OPTIONS"):
        level = logging.DEBUG
    else:
        level = logging.INFO
    ms: float = (time.monotonic() - g.start) * 1000
    Log.get("REST").log(level, LogEntry(request.method, request.path, status=response.status_code, elapsed_ms=round(ms)))
    return response


@app.get("/")
def get_slash() -> Response:
    """
    The greeting
    ---
    tags:
      - General
    responses:
      200:
        description: a line of text that says what this is
    """
    return host.greeter()


@app.get("/host")
def get_host() -> Response:
    """
    Heartbeat: a small request that needs no context and completes instantly
    ---
    tags:
      - Host
    responses:
      200:
        description: the host is reachable, the body is empty
    """
    return host.heartbeat()


@app.post("/host/threadlimit/<int:count>")
def post_host_threadlimit(count: int) -> Response:
    """
    How many CPU and disk steps run at once, the drives not counted
    ---
    tags:
      - Host
    parameters:
      - name: count
        in: path
        type: integer
        required: true
        description: between 1 and the number of threads of the host, which is the default
    responses:
      200:
        description: thread limit set
      400:
        description: out of range
    """
    return host.setThreadlimit(count)


@app.get("/host/debug")
def get_host_debug() -> Response:
    """
    Entry point for debugging, does something only if Host.DEBUG is set
    ---
    tags:
      - Host
    responses:
      418:
        description: no bugs found
      400:
        description: Host.DEBUG is set
    """
    return host.debug()


@app.get("/host/status")
def get_host_status() -> Response:
    """
    The host as the last heartbeat saw it (every 30 s)
    ---
    tags:
      - Host
    responses:
      200:
        description: timestamp, hostname, host_uuid (/etc/machine-id), ip_addr, uptime in s, cpu_by_core in percent, thread_count, thread_limit, mem in bytes, load, tape_drives, mounts, jobs (per caller), errors (how many) and last_response
    """
    return host.status()


@app.get("/host/drives")
def get_host_drives() -> Response:
    """
    The tape drives of the host as the last heartbeat saw them
    ---
    tags:
      - Host
    responses:
      200:
        description: timestamp, tape_drives and the messages of the search
      204:
        description: no tape drive found
    """
    return host.drives()


@app.get("/host/drives/<int:drive>")
def get_host_drive(drive: int) -> Response:
    """
    One tape drive as it is now, from its steps and the last heartbeat
    ---
    tags:
      - Drives
    parameters:
      - $ref: '#/parameters/drive'
    responses:
      200:
        description: timestamp and tape_drive, as one item of /host/drives
      404:
        description: no such drive, or it is gone
    """
    return host.drive(drive)


@app.post("/host/drives/<int:drive>/rewind")
def post_host_drive_rewind(drive: int) -> Response:
    """
    Rewind a loaded tape; queued, not waited for: the state of the drive shows how it went
    ---
    tags:
      - Drives
    parameters:
      - $ref: '#/parameters/drive'
    responses:
      202:
        description: queued
      404:
        description: no such drive, or it is gone
      409:
        description: refused, the answer says why (the drive is released, the drive has orders, no tape, the cartridge is not loaded, the drive is not ready)
    """
    return host.rewind(drive)


@app.post("/host/drives/<int:drive>/eject")
def post_host_drive_eject(drive: int) -> Response:
    """
    Eject a loaded tape; queued, not waited for: the state of the drive shows how it went
    ---
    tags:
      - Drives
    parameters:
      - $ref: '#/parameters/drive'
    responses:
      202:
        description: queued
      404:
        description: no such drive, or it is gone
      409:
        description: refused, the answer says why (the drive is released, the drive has orders, no tape, the cartridge is unloaded already, the drive is not ready)
    """
    return host.eject(drive)


@app.post("/host/drives/<int:drive>/load")
def post_host_drive_load(drive: int) -> Response:
    """
    Load the cartridge that sits unloaded in the drive (after an eject); queued, not waited for: the state of the drive shows how it went
    ---
    tags:
      - Drives
    parameters:
      - $ref: '#/parameters/drive'
    responses:
      202:
        description: queued
      404:
        description: no such drive, or it is gone
      409:
        description: refused, the answer says why (the drive is released, the drive has orders, a tape is loaded, no cartridge, the drive is not ready)
    """
    return host.load(drive)


@app.post("/host/drives/<int:drive>/release")
def post_host_drive_release(drive: int) -> Response:
    """
    Give the drive back: its SCSI reservation is released and not taken again until reserve; until then tbkd does
    not ask the drive and refuses every other path of it, so a dd by hand works
    ---
    tags:
      - Drives
    parameters:
      - $ref: '#/parameters/drive'
    responses:
      200:
        description: released
      404:
        description: no such drive, or it is gone
      409:
        description: the drive has orders, or it refused, with the reason
    """
    return host.reservation(drive, reserve=False)


@app.post("/host/drives/<int:drive>/reserve")
def post_host_drive_reserve(drive: int) -> Response:
    """
    Take the drive again: nobody on another path or host can use it
    ---
    tags:
      - Drives
    parameters:
      - $ref: '#/parameters/drive'
    responses:
      200:
        description: reserved
      404:
        description: no such drive, or it is gone
      409:
        description: the drive has orders, or it refused, with the reason
    """
    return host.reservation(drive, reserve=True)


@app.post("/host/drives/<int:drive>/toc")
def post_host_drive_toc(drive: int) -> Response:
    """
    Read the leading TOC, to see which tape it is before a restore asks for the passphrase; queued, not waited for: job shows how it went
    ---
    description: >-
      A job of the host: rewind, read the leading TOC, rewind, check. Then job is OPEN and holds the header
      (fingerprint, created, hostname, body_cipher, ...), or FAILED and says why: a tape without a cleanly read
      leading TOC needs a format.
    tags:
      - Drives
    parameters:
      - $ref: '#/parameters/drive'
    responses:
      202:
        description: queued
      404:
        description: no such drive, or it is gone
      409:
        description: refused, the answer says why (the drive is released, the drive has orders, its job is still running, another job of the host runs, no tape, the cartridge is not loaded, the drive is not ready)
    """
    return host.toc(drive)


@app.get("/host/drives/<int:drive>/job")
def get_host_drive_job(drive: int) -> Response:
    """
    The last request of the drive (toc, write, restore, format, benchmark) and how it went
    ---
    description: >-
      The job keeps what it did, also after its entries left /host/jobs. state is NEW, RUNNING, OPEN (the leading TOC
      is read, a restore may follow), COMPLETED, FAILED, REFUSED (a write or restore found another tape than toc read,
      and touched nothing), CANCELLED or ABORTED; messages say why; files are those of a write or restore.
      steps say what runs: every entry of the job, as in /host/jobs; the depends_on and wait_for of a waiting step are
      ids in the same steps, with their state and command.progress.
    tags:
      - Drives
    parameters:
      - $ref: '#/parameters/drive'
    responses:
      200:
        description: >-
          timestamp, request and job. toc, restore: runlist, state, drive, target, validate, header (of the leading
          TOC), messages, files (id, path, state, messages). write: runlist, state, source, encryption, checksum,
          fingerprint, drive, messages, files. format: runlist, state, drive, fingerprint, header (of the BLANK TOC),
          messages. benchmark: runlist, state, drive, ideal_mib_s, bytes_per_candidate, results (blocksize, id of its
          write in steps, state, mib_s, percent_of_ideal), blocksize (the pick), note, messages. All of them last: steps
      204:
        description: the drive had no request since tbkd started
      404:
        description: no such drive, or it is gone
    """
    return host.job(drive)


@app.post("/host/drives/<int:drive>/write")
def post_host_drive_write(drive: int) -> Response:
    """
    Write a directory to the tape that toc looked at, from its begin; queued, not waited for: job shows how it went
    ---
    description: >-
      The job of the tape: rewind, leading TOC, per file checksum and write, trailing TOC, rewind, eject if asked. It
      continues the look of toc: the last request of the drive must be a toc that found a leading TOC, on the tape that
      is still in the drive; the fingerprint is the one that look found. The source is scanned during the request. The
      block size comes from the drive, the capacity from the tape. Unencrypted unless a passphrase is given, then
      AES256CBC unless encryption names another mode; a weak CPU may skip encryption and checksum.
    tags:
      - Drives
    parameters:
      - $ref: '#/parameters/drive'
      - name: body
        in: body
        required: true
        schema:
          type: object
          required: [source]
          example: {"source": "/mnt/to_tape", "passphrase": "secret", "encryption": "AES256CBC"}
          properties:
            source:
              type: string
              description: the directory to write, sub directories included
            passphrase:
              type: string
              description: the passphrase of the tape; without one the tape is written unencrypted
            encryption:
              type: string
              enum: [NONE, AES128CBC, AES256CBC, AES128CTR, AES256CTR]
              description: in any case; AES256CBC with a passphrase, NONE without one. A mode needs a passphrase, NONE takes none
            checksum:
              type: string
              enum: [MD5, SHA256, SHA512, NONE]
              default: SHA256
              description: in any case; NONE leaves the files of a restore unchecked
            eject:
              type: boolean
              default: false
              description: eject the tape after a good write
    responses:
      202:
        description: queued
      400:
        description: refused, the answer says why (the body, a field it does not know, an unknown encryption or checksum, a mode without a passphrase, NONE with one, a source that cannot be scanned or holds what is no regular file)
      404:
        description: no such drive, or it is gone
      409:
        description: refused, the answer says why (no toc since the last job of the drive, its leading TOC was not read, the tape changed since, the drive is released, the drive has orders, its job is still running, a job of the tape runs, no files, no usable tape, write protected, the files do not fit)
    """
    return host.write(drive, request.get_json(silent=True))


@app.post("/host/drives/<int:drive>/restore")
def post_host_drive_restore(drive: int) -> Response:
    """
    Restore the whole tape into a directory; queued, not waited for: job shows how it went
    ---
    description: >-
      The job of the tape: every file is read, decrypted and compared with its checksum; the trailing TOC decides
      whether the result can be trusted. It continues the look of the drive (the heartbeat reads the TOC of every new
      tape, or toc): the passphrase opens the TOC that look kept, nothing is read from the tape before the job runs, and
      a wrong passphrase queues nothing. The look stays for the next request.
    tags:
      - Drives
    parameters:
      - $ref: '#/parameters/drive'
      - name: body
        in: body
        required: true
        schema:
          type: object
          required: [target]
          example: {"target": "/mnt/restore", "passphrase": "secret"}
          properties:
            target:
              type: string
              description: the directory to restore into, it must not hold the files yet
            passphrase:
              type: string
              description: the passphrase of an encrypted tape; an unencrypted one takes none
            validate:
              type: boolean
              default: true
              description: false compares no file with its checksum, at the request's own risk; the trailing TOC still decides
    responses:
      202:
        description: queued
      400:
        description: refused, the answer says why (the body, a field it does not know, an encrypted tape without a passphrase, a plain one with one, a wrong passphrase)
      404:
        description: no such drive, or it is gone
      409:
        description: refused, the answer says why (the leading TOC of this tape is not read yet or was not found, the drive is released, the drive has orders, its job is still running, a job of the tape runs, the tape is blank or its write failed, a file exists in the target, the target is too small or cannot be made)
    """
    return host.restore(drive, request.get_json(silent=True))


@app.post("/host/drives/<int:drive>/format")
def post_host_drive_format(drive: int) -> Response:
    """
    Format the tape: a BLANK TOC at its begin, which destroys everything on the tape; queued, not waited for: job shows how it went
    ---
    description: >-
      A job of the drive: rewind, the BLANK TOC, rewind. Its fingerprint is that of the cartridge memory, else a new
      one, which an empty chip gets after the TOC; a chip that takes none stops nothing, messages say so. It needs no
      look and asks for nothing: whoever asks for it has decided. Then job holds the fingerprint and the header, or is
      FAILED and says why; the heartbeat reads the TOC again, a write can follow.
    tags:
      - Drives
    parameters:
      - $ref: '#/parameters/drive'
    responses:
      202:
        description: queued
      404:
        description: no such drive, or it is gone
      409:
        description: refused, the answer says why (the drive is released, the drive has orders, its job is still running, another job of the drive runs, no tape, the cartridge is not loaded, the drive is not ready, write protected)
    """
    return host.format(drive)


@app.post("/host/drives/<int:drive>/benchmark")
def post_host_drive_benchmark(drive: int) -> Response:
    """
    Measure the write rate for several block sizes; overwrites the tape from its begin, it needs a format after. Queued, not waited for: job shows how it went
    ---
    description: >-
      A job of the drive: for each block size a rewind and incompressible data from the begin of the tape, a rewind at
      the end. A candidate writes for seconds at the ideal rate of the tape type (100 MB/s if it is unknown), only the
      middle of the run counts; one that fails stops nothing. Then job holds the rate per block size and the pick, the
      smallest with 90 % of the ideal rate; FAILED if nothing could be measured. It asks for nothing; the heartbeat
      reads the TOC again and finds none.
    tags:
      - Drives
    parameters:
      - $ref: '#/parameters/drive'
      - name: body
        in: body
        required: false
        schema:
          type: object
          example: {"seconds": 120, "blocksizes": [128, 256, 512]}
          properties:
            seconds:
              type: integer
              minimum: 1
              default: 120
              description: duration of one candidate at the ideal rate
            blocksizes:
              type: array
              items:
                type: integer
                minimum: 1
              description: candidates in KiB, by default 128, 64, 256, 384, 512, 1024 and 4096
    responses:
      202:
        description: queued
      400:
        description: refused, the answer says why (the body is no JSON object, a field it does not know, seconds or blocksizes are no whole numbers above 0)
      404:
        description: no such drive, or it is gone
      409:
        description: refused, the answer says why (the drive is released, the drive has orders, its job is still running, another job of the drive runs, no tape, the cartridge is not loaded, the drive is not ready, write protected)
    """
    return host.benchmark(drive, request.get_json(silent=True) if request.get_data() else {})     # no body: the defaults


@app.post("/host/drives/<int:drive>/cancel")
def post_host_drive_cancel(drive: int) -> Response:
    """
    End the job of the drive cleanly: the last request, else the heartbeat's look; answered at once, job shows it CANCELLED
    ---
    description: >-
      What waits never runs, what runs is asked to end and killed if it does not; a running rewind or eject is waited
      for. A restore keeps the files read to their end, unchecked, and removes the others; a write that has begun on the
      tape rewinds and writes a CANCELLED TOC to its begin, which hides every file behind it; the others rewind.
    tags:
      - Drives
    parameters:
      - $ref: '#/parameters/drive'
    responses:
      202:
        description: the job is ending
      404:
        description: no such drive, or it is gone
      409:
        description: refused, no job of the drive runs
    """
    return host.end(drive, abort=False)


@app.post("/host/drives/<int:drive>/abort")
def post_host_drive_abort(drive: int) -> Response:
    """
    Emergency stop of the job of the drive: the last request, else the heartbeat's look; answered at once, job shows it ABORTED
    ---
    description: >-
      Every command of the job is ended at once (asked first, killed if it does not react), its closing steps too; a
      running rewind or eject is waited for. The tape is left invalid, a restore leaves its target as it is. It also
      ends a cancel that hangs.
    tags:
      - Drives
    parameters:
      - $ref: '#/parameters/drive'
    responses:
      202:
        description: the job is ending
      404:
        description: no such drive, or it is gone
      409:
        description: refused, no job of the drive runs
    """
    return host.end(drive, abort=True)


@app.get("/host/mounts")
def get_host_mounts() -> Response:
    """
    The mounted file systems as the last heartbeat saw them, without tmpfs, devtmpfs and efivarfs
    ---
    tags:
      - Host
    responses:
      200:
        description: timestamp and mounts, each with filesystem, fstype, size, used, avail (bytes) and mountpoint
    """
    return host.mounts()


@app.get("/host/jobs")
def get_host_jobs() -> Response:
    """
    The job registry by caller, as it is now: the results of a caller are kept until it asks for something new
    ---
    tags:
      - Jobs
    responses:
      200:
        description: list of caller (tape fingerprint, host_uuid, or host_uuid/poll), state (RUNNING, FAILED, COMPLETED) and entries
    """
    return host.jobs()


@app.get("/host/errors")
def get_host_errors() -> Response:
    """
    The job lists that failed, kept until deleted or until tbkd restarts
    ---
    tags:
      - Jobs
    responses:
      200:
        description: list of id, caller, count, first, last, errors (action, affects, exit_code, message) and entries; the latest at the end
    """
    return host.errors()


@app.delete("/host/errors")
def delete_host_errors() -> Response:
    """
    Delete all errors
    ---
    tags:
      - Jobs
    responses:
      200:
        description: how many were deleted
    """
    return host.deleteErrors()


@app.delete("/host/errors/<error_id>")
def delete_host_error(error_id: str) -> Response:
    """
    Delete one error
    ---
    tags:
      - Jobs
    parameters:
      - name: error_id
        in: path
        type: string
        required: true
    responses:
      200:
        description: deleted
      404:
        description: no such error
    """
    return host.deleteError(error_id)


@app.get("/host/version")
def get_host_version() -> Response:
    """
    The version of the backend
    ---
    tags:
      - Host
    responses:
      200:
        description: name, version as text and as the 16 bit value that is stored on tape
        schema:
          type: object
          properties:
            name:
              type: string
              example: tbkd
            version:
              type: string
              example: 4.0.0
            word:
              type: integer
              example: 16384
    """
    return host.version()


@app.get("/host/log")
def get_host_log() -> Response:
    """
    The log of the backend, the newest 10000 entries since its start, the oldest first
    ---
    tags:
      - Host
    parameters:
      - name: after
        in: query
        type: integer
        required: false
        description: only entries with a higher number, for polling pass the number of the last one you have
    responses:
      200:
        description: list of entries
        schema:
          type: array
          items:
            type: object
            properties:
              number:
                type: integer
                example: 1796033041000
              time:
                type: string
                example: "2026-11-30T11:24:01.482+01:00"
              domain:
                type: string
                example: JOB
              level:
                type: string
                example: ERROR
              action:
                type: string
                description: what is done; this and all of the above are in every entry, the rest only where it says something
                example: WRITE
              affects:
                type: string
                description: the file, drive, path or runlist it concerns
                example: d01/file_0001.bin
              event:
                type: string
                enum: [QUEUE, START, END, THEN]
                description: steps of a job only
              state:
                type: string
                example: FAILED
              elapsed_ms:
                type: integer
                example: 500
              change:
                type: object
                description: a change of state
                properties:
                  from:
                    type: string
                    example: NO_TAPE
                  to:
                    type: string
                    example: ONLINE
              job:
                type: object
                description: only for a step of a job
                properties:
                  id:
                    type: string
                    description: id of the entry in /host/jobs, the same for START and END
                  drive:
                    type: string
                    description: id of the drive of the request, empty if none
                  kind:
                    type: string
                    enum: [TAPE, CPU, SYS]
              status:
                type: integer
                description: HTTP status of a request
              exit_code:
                type: integer
              details:
                type: array
                items:
                  type: string
              stderr:
                type: string
                description: last line of STDERR of what failed
              traceback:
                type: string
      400:
        description: after is no number
    """
    return host.log(request.args.get("after", "0"))


def main() -> None:
    parser = argparse.ArgumentParser(description="tbkd, the tape backend: a REST server on port 5533")
    parser.add_argument("--toc-dir", default=Host.TOC_DIR, help="directory of the TOC library (default %(default)s)")
    host.tocDir = os.path.abspath(parser.parse_args().toc_dir)
    Log.setup()
    Job.KillAtExit()        # a stop of the service takes every running command with it
    logging.getLogger("werkzeug").setLevel(logging.ERROR)       # the requests are logged by log_request()
    server = make_server(ADDRESS, PORT, app, threaded=True)     # first: a second tbkd ends here and takes no drive
    Job.Work()              # the steps of the drives run in the queue
    Log.get("REST").info(LogEntry("LISTEN", f"{ADDRESS}:{PORT}", details=(f"{Version.NAME} {Version.text()}",)))
    host.start()            # the heartbeat finds and reserves the drives, in its own thread: a hung one does not delay the server
    try:
        server.serve_forever()
    finally:            # a stop (SIGTERM) or Ctrl+C: the drives go back to the host
        host.shutdown()


if __name__ == "__main__":
    main()
