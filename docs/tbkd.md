# tbkd

`tbkd.py` and `tbkd.service`: the backend, a REST server on port 5533.

## Purpose

tbkd is the one interface of the backend for frontends and operators. It runs as a systemd service whenever the host
runs, owns the tape drives while it runs, and answers with the state of host, drives, jobs and log.

## Design

- **Flask with Swagger** (Flasgger). The routes only hand the request to [Host](backend/Host.md) and return its
  `Response`; the YAML in each route's docstring is the API description at `/apidocs/`. What each path does inside,
  hop by hop: [api.md](api.md).
- **One global object**, `host`. The server is threaded; every request is answered by `Host`.
- **Plain HTTP on all addresses, no login.** Bring your own security: whoever exposes tbkd beyond a trusted network
  puts HTTPS and authentication in front of it.
- **Start order:** the socket first (a second tbkd fails there and takes no drive), then the scheduler
  (`Job.Work()`), then the heartbeat in its own thread, which finds and reserves the drives while the server already
  answers. A hung drive never delays the start.
- **Every request is one log entry** in the domain `REST`: DEBUG if it only reads, INFO if it changes something, ERROR
  for a 5xx; with method, path, status and duration. An exception in a request is logged there with its traceback.
- **The stop gives the drives back** (`Host.shutdown()`), also on SIGTERM and Ctrl+C.
- **The backend is a black box.** Its directories (`/var/lib/tbkd`) are its own; whoever changes them is on their own.
- **One command line argument**, `--toc-dir`, the TOC library (default `/var/lib/tbkd/tocs`). Everything else is set
  at run time through the API; the port is fixed.

## The systemd unit

| Setting | Why |
|---------|-----|
| `Restart=always`, `RestartSec=5`, `StartLimitIntervalSec=0` | tbkd runs whenever the host does; systemd never gives up |
| `StateDirectory=tbkd`, mode 0700 | creates `/var/lib/tbkd`, the parent of the TOC library |
| `KillMode=mixed` | a stop signals tbkd only. tbkd ends its commands itself; otherwise a `dd` would die under the running scheduler, which would then start the closing steps of its job |
| `TimeoutStopSec=180` | room for `Host.STOP_WAIT` (150 s): a running rewind or eject is waited for |
| `SuccessExitStatus=143` | the stop ends with 128 + SIGTERM (`Job.KillAtExit`) |
| `Environment=TBKD_LOG=` | the place for log levels per domain |

## Installation

The unit expects a git clone in `/opt/rutbs4`; an update is `git pull --ff-only` and a restart.

```
sudo apt install python3-flask python3-flasgger python3-psutil
sudo ln -s /opt/rutbs4/tbkd.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now tbkd
curl http://127.0.0.1:5533/host/version
journalctl -u tbkd -o short-iso-precise
```

Fedora has no Flasgger package: `python3 -m venv ~/.venvs/tbkd && ~/.venvs/tbkd/bin/pip install -r docs/requirements.txt`.

After a crash the drives stay reserved: `systemctl restart tbkd`, then `systemctl stop tbkd` releases them. While a
command line program uses a drive, stop tbkd: its heartbeat opens the device every 30 s, and a `dd` that opens it at
that moment fails with EBUSY.

## TODO

- The rest of the drive control: the paths that answer 501 today (toc, write, restore, format, benchmark, job, cancel,
  abort) and what is still open about rewind, eject, load and release, in order in [Host](backend/Host.md).
- Move the log receiver into tbkd and drop `logd.py` (see [Log](backend/Log.md)).
- From the API diagrams ([findings](api.md#findings)): 8, a 501 is logged as ERROR.

## Tests

[UT_Tbkd](tests/UT_Tbkd.md).
