# Host

`backend/Host.py`: the logic behind the REST API, and the heartbeat of the host.

## Purpose

`tbkd.py` only routes. Every request ends in a method of `Host`, which answers with a [Response](Response.md). `Host`
also owns the drives while tbkd runs: it finds and reserves them, looks at them regularly and releases them at the
end.

## Design

- **The heartbeat looks, the requests read.** Every 30 s (`HEARTBEAT`) a beat clears what the previous one asked
  from the job registry (`Job.Recycle(PollCaller)`), searches the drives (a new one is reserved at once), polls every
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
- **A drive is named by its id or by one of its `nst` devices** (`/host/drives/naa.50050763121a839e`,
  `/host/drives/nst0`). The id is the wwid; a drive without one has its device path as its id, which cannot be part of
  a URL, so the name of the device is taken as well. A wwid that two drives share (see [TD_Pool](TD_Pool.md)) names
  the first; the device names each.
- **One drive is described as it is now**, not from the snapshot: the state of its steps changes between two beats.
  Describing a drive asks it nothing, except which tape a load that just finished brought.
- **Rewind, eject and load are answered at once** (202): they are queued, and the state of the drive shows how they
  went. While the drive has orders they are refused (409); queued, they would run after the job, long after the
  operator asked.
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
| `drives()` | `GET /host/drives` | `timestamp`, `tape_drives`, `messages`; 204 without drives and without errors |
| `drive(name)` | `GET /host/drives/<drive>` | `timestamp`, `tape_drive`: the drive as it is now; 404 for an unknown drive |
| `step(name, step)` | `POST /host/drives/<drive>/rewind`, `eject`, `load` | 202, queued; 409 while the drive has orders |
| `reservation(name, reserve)` | `POST /host/drives/<drive>/release`, `reserve` | 200; 409 while the drive has orders, or with the reason it refused |
| `planned(name, request)` | `POST /host/drives/<drive>/toc`, `write`, `restore`, `format`, `benchmark`, `cancel`, `abort`; `GET .../job` | 501, not built yet |
| `mounts()` | `GET /host/mounts` | `timestamp`, `mounts` without `tmpfs`, `devtmpfs`, `efivarfs` |
| `jobs()` | `GET /host/jobs` | the registry by caller, as it is now |
| `errors()`, `deleteErrors()`, `deleteError(id)` | `GET`, `DELETE /host/errors[/<id>]` | the error archive; 404 for an unknown id |
| `setThreadlimit(n)` | `POST /host/threadlimit/<n>` | 400 unless 1 ≤ n ≤ CPU count |
| `log(after)` | `GET /host/log?after=<n>` | the kept log entries; 400 if `after` is no number |
| `debug()` | `GET /host/debug` | 418; with `Host.DEBUG` set, the place to try something out |

`Host(machine_id, pool, tocDir)`: the machine id file, what finds the drives (the tests hand in a fake pool), and
the TOC library, which `start()` creates. `beat()` is one heartbeat; `start()` / `stop()` run them in a thread.

## TODO

- Build the planned paths of a drive, one at a time; each request of a drive (`toc`, `write`, `restore`, `format`,
  `benchmark`) is kept per drive for `GET .../job`. Cancel and abort need `Job` first ([Job](Job.md)).
- Decrypting and importing a TOC through the API.
- A released drive is still asked by the heartbeat; leave it alone, so a `dd` by hand works while tbkd runs.
- The machine id file as a command line argument; the heartbeat interval through the API.
- A tape swapped between two beats that looks the same keeps the old chip data until a job asks.

## Tests

[UT_Host](../tests/UT_Host.md); through HTTP in [UT_Tbkd](../tests/UT_Tbkd.md).
