# Host

`backend/Host.py`: the logic behind the REST API, and the heartbeat of the host.

## Purpose

`tbkd.py` only routes. Every request ends in a method of `Host`, which answers with a [Response](Response.md). `Host`
also owns the drives while tbkd runs: it finds and reserves them, looks at them regularly and releases them at the
end.

## Design

- **The heartbeat looks, the requests read.** Every 30 s (`HEARTBEAT`) a beat lets the drives take over what their
  finished steps did, then clears what the previous one asked from the job registry (`Job.Recycle(PollCaller)`;
  rewind, eject and load belong to it), searches the drives (a new one is reserved at once), polls every
  idle drive (`TapeDrive.poll()`), and takes load, memory, mounts and the job summary. `status`, `drives` and
  `mounts` answer from that snapshot with its timestamp; nobody is asked during a request. A drive with orders is
  never asked.
- **The host is online whatever its drives do.** A search that fails, a drive that cannot be set up or described:
  part of the answer and logged once, never an exception and never a missing answer.
- **The drives belong to tbkd while it runs.** `shutdown()` stops the scheduler first (no closing step of a stopped
  job may start), ends the heartbeat, waits for a running rewind, eject or load (they cannot be interrupted), kills
  everything else and releases every drive. A drive that is still busy after its `dd` ended is asked again every
  second. All waiting together is limited to 150 s (`STOP_WAIT`, below the 180 s of the systemd unit). After a crash
  the drives stay reserved until tbkd is started and stopped again. The operator gets one drive back with `release`;
  the heartbeat does not reserve it again until `reserve`. It still asks the drive every 30 s, so a `dd` by hand
  needs tbkd stopped ([tbkd](../tbkd.md)).
- **The fingerprint of the host** is `/etc/machine-id`. It is `Job.host`, the caller of the host's batch jobs, and
  `host_uuid` in the status, so a frontend can recognise the host.
- **A drive is named by its index** in `/host/drives` (`/host/drives/0`). It keeps it while tbkd runs
  ([TD_Pool](TD_Pool.md)): a new drive is added at the end, a drive that is gone leaves `null` and its paths answer
  404. An index that moved would send an eject to another drive. After a restart of tbkd the list is new.
- **One drive is described as it is now**, not from the snapshot: the state of its steps changes between two beats.
  Describing a drive asks it nothing, except which tape a load that just finished brought.
- **Rewind, eject and load each have their own path and rule.** The drive is asked what is in it right before (the
  heartbeat's look can be 30 s old), and the step is refused (409, with the reason) unless it makes sense:

  | Step | Allowed with the tape | Refused |
  |------|-----------------------|---------|
  | rewind | `ONLINE`, `WRITE_PROTECT` | `NO_TAPE`, `UNLOADED`, `NOT_READY` |
  | eject | `ONLINE`, `WRITE_PROTECT`, `UNLOADED` | `NO_TAPE`, `NOT_READY` |
  | load | `UNLOADED` (after an eject; a drive loads an inserted cartridge by itself) | `ONLINE`, `WRITE_PROTECT`, `NO_TAPE`, `NOT_READY` |

  `UNKNOWN` (the drive does not say) is no reason to refuse, as for a job. While the drive has orders every step is
  refused and the drive is not asked; queued, the step would run after the job, long after the operator asked. An
  allowed step is queued and answered at once (202); the state of the drive shows how it went.
- **The last answer is kept** in `response` and shown in the status, except for heartbeat, status, a single drive,
  jobs, errors and log (polled or big).
- Nothing is redacted: file names and paths are in the answers (bring your own security).
- Configuration (thread limit, later paths) is set at run time through the API and held in memory; the frontend
  provides it. Clients (GUI, CLI) live outside this repository.
- Long operations will not block a request: a `POST` returns the job, its progress is polled (`GET /host/jobs`).
- **Every path of a drive is described before it is built.** Swagger shows the request and the planned answers of
  `toc`, `write`, `restore`, `format`, `benchmark`, `job`, `cancel` and `abort`; until each is built it answers 501.

## How it works

| Method | Path | Answer |
|--------|------|--------|
| `greeter()` | `GET /` | 200, `THIS IS A TBKD BACKEND!` |
| `heartbeat()` | `GET /host` | 200, empty |
| `version()` | `GET /host/version` | `{"name": "tbkd", "version": "4.0.0", "word": 16384}` |
| `status()` | `GET /host/status` | `timestamp`, `hostname`, `host_uuid`, `ip_addr`, `uptime`, `cpu_by_core`, `thread_count`, `thread_limit`, `mem`, `load`, `tape_drives`, `mounts`, `jobs`, `errors`, `last_response` |
| `drives()` | `GET /host/drives` | `timestamp`, `tape_drives` (`null` where a drive is gone), `messages`; 204 without drives and without errors |
| `drive(index)` | `GET /host/drives/<drive>` | `timestamp`, `tape_drive`: the drive as it is now; 404 for an unknown or gone drive |
| `rewind(index)`, `eject(index)`, `load(index)` | `POST /host/drives/<drive>/rewind`, `eject`, `load` | 202, queued; 409 with the reason |
| `reservation(index, reserve)` | `POST /host/drives/<drive>/release`, `reserve` | 200; 409 while the drive has orders, or with the reason it refused |
| `planned(index, request)` | `POST /host/drives/<drive>/toc`, `write`, `restore`, `format`, `benchmark`, `cancel`, `abort`; `GET .../job` | 501, not built yet |
| `mounts()` | `GET /host/mounts` | `timestamp`, `mounts` without `tmpfs`, `devtmpfs`, `efivarfs` |
| `jobs()` | `GET /host/jobs` | the registry by caller, as it is now |
| `errors()`, `deleteErrors()`, `deleteError(id)` | `GET`, `DELETE /host/errors[/<id>]` | the error archive; 404 for an unknown id |
| `setThreadlimit(n)` | `POST /host/threadlimit/<n>` | 400 unless 1 ≤ n ≤ CPU count |
| `log(after)` | `GET /host/log?after=<n>` | the kept log entries; 400 if `after` is no number |
| `debug()` | `GET /host/debug` | 418; with `Host.DEBUG` set, the place to try something out |

`Host(machine_id, pool, tocDir)`: the machine id file, what finds the drives (the tests hand in a fake pool), and
the TOC library, which `start()` creates. `beat()` is one heartbeat; `start()` / `stop()` run them in a thread.

## TODO

The rest of the drive control through the API:

1. `toc` and `job` (a restore needs both): reading the TOC is a job; each request of a drive is kept per drive for
   `GET .../job`, with its state and messages.
2. `write`, then `restore`, `format` and `benchmark`, one at a time, each with its own rule like rewind, eject and
   load (which tape state it takes, what it refuses).
3. `cancel` and `abort` need `Job` first: end a job cleanly, and the emergency stop ([Job](Job.md)).
4. The steps of a job ask the drive first, as the operator's steps do ([TapeDrive](TapeDrive.md)).
5. A released drive: it still takes rewind, eject and load, and the heartbeat still asks it. Leave it alone until
   `reserve`, so a `dd` by hand works while tbkd runs.
6. A client cannot tell that tbkd restarted and the indices of the drives may be new: the start of tbkd in the status.
7. Not tried on a drive: an eject of an `UNLOADED` cartridge.
8. When 1 to 3 are built, `rest/` goes ([rest](../rest/README.md)).

Besides:

- Decrypting and importing a TOC through the API.
- The machine id file as a command line argument; the heartbeat interval through the API.
- A tape swapped between two beats that looks the same keeps the old chip data until a job asks.
- From the API diagrams ([findings](../api.md#findings)): 1, `Job.lock` is held while the drive answers; 5, rewind,
  eject and load as one method; 6, `Occupied()` checked once; 9, the heartbeat depends on its order; 10, the name of
  `heartbeat()`.

## Tests

[UT_Host](../tests/UT_Host.md); through HTTP in [UT_Tbkd](../tests/UT_Tbkd.md).
