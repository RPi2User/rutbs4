# Host

`backend/Host.py`: the logic behind the REST API, and the heartbeat of the host.

## Purpose

`tbkd.py` only routes. Every request ends in a method of `Host`, which answers with a [Response](Response.md). `Host`
also owns the drives while tbkd runs: it finds and reserves them, looks at them regularly and releases them at the
end.

## Design

- **The heartbeat looks, the requests read.** Every 30 s (`HEARTBEAT`) a beat clears what the previous one asked
  from the job registry (`Job.Recycle(PollCaller)`; rewind, eject and load belong to it), searches the drives (a new
  one is reserved at once), polls every idle drive (`TapeDrive.poll()`), reads the TOC of every tape it has not
  looked at (below), and takes load, memory, mounts and the job summary. `status`, `drives` and `mounts` answer from that snapshot with its timestamp; nobody is asked during a
  request. A drive with orders is never asked. The drives keep their steps until they have taken them over
  ([TapeDrive](TapeDrive.md)), so the beat may forget them in any order.
- **The host is online whatever its drives do.** A search that fails, a drive that cannot be set up or described:
  part of the answer and logged once, never an exception and never a missing answer.
- **The drives belong to tbkd while it runs.** `shutdown()` stops the scheduler first (no closing step of a stopped
  job may start), ends the heartbeat, waits for a running rewind, eject or load (they cannot be interrupted), kills
  everything else and releases every drive. A drive that is still busy after its `dd` ended is asked again every
  second. All waiting together is limited to 150 s (`STOP_WAIT`, below the 180 s of the systemd unit). After a crash
  the drives stay reserved until tbkd is started and stopped again. The operator gets one drive back with `release`;
  the heartbeat does not reserve it again until `reserve`. It still asks the drive every 30 s, so a `dd` by hand
  needs tbkd stopped ([tbkd](../tbkd.md)).
- **The fingerprint of the host** is `/etc/machine-id`. It is `Job.host`, the start of the callers of the host and
  of its drives, and `host_uuid` in the status, so a frontend can recognise the host.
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
  | eject | `ONLINE`, `WRITE_PROTECT` | `NO_TAPE`, `UNLOADED` (out already, the drive answers EIO and stays `ERROR`), `NOT_READY` |
  | load | `UNLOADED` (after an eject; a drive loads an inserted cartridge by itself) | `ONLINE`, `WRITE_PROTECT`, `NO_TAPE`, `NOT_READY` |

  `UNKNOWN` (the drive does not say) is no reason to refuse, as for a job. While the drive has orders every step is
  refused and the drive is not asked; queued, the step would run after the job, long after the operator asked. An
  allowed step is queued and answered at once (202); the state of the drive shows how it went.
- **The last answer is kept** in `response` and shown in the status, except for heartbeat, status, a single drive,
  the job of a drive, jobs, errors and log (polled or big).
- Nothing is redacted: file names and paths are in the answers (bring your own security).
- Configuration (thread limit, later paths) is set at run time through the API and held in memory; the frontend
  provides it. Clients (GUI, CLI) live outside this repository.
- Long operations will not block a request: a `POST` returns the job, its progress is polled (`GET /host/jobs`).
- **The heartbeat reads the TOC of every tape it has not looked at**, so the tape is known when a client asks:
  rewind, read, rewind, check ([ReadJob](ReadJob.md) `look()`, a list of the drive, `Job.DriveCaller()`, so the
  drives look side by side). Once per tape, however it went: a tape without a TOC is `FAILED` and not read again
  until the drive finds another tape. Not for a released drive, not while the drive has orders or its job runs.
  A tape that was just found has its chip read first, so the look comes with the next beat, within about a minute.
  The look of each drive is kept in `looks`, apart from the last request of a client: `job` keeps showing a write
  while the heartbeat looks again after it. The drive is described with what the look found (`toc`: `state`,
  `fingerprint`, `header`, `messages`; `null` until there is a look of this tape), in the snapshot and as it is now.
- **A request of a drive is a job, and the drive keeps the last one.** `toc` reads the TOC again on request, the
  same look as the heartbeat's, and answers 202 at once. `job` shows the last request of the
  drive and its job: `RUNNING`, then `OPEN` with the header of the leading TOC, or `FAILED` with the reason. The job
  keeps its entries and what it found, so the answer stays when the registry forgets the entries (the next look of
  the drive does). The requests are kept by the id of the drive while tbkd runs; `job` answers 204 for a drive that
  had none.
- **`toc` has its own rule, like the steps:** refused (409, with the reason) while the drive has orders, while its
  last job still runs (`job` would lose it), and without a usable tape (`NO_TAPE`, `UNLOADED`, `NOT_READY`; the drive is asked right before,
  `requireTape()`). A tape without a cleanly read leading TOC is no refusal: the job is `FAILED` and says why, the
  tape needs a format.
- **`write` continues the look of the drive** (the heartbeat's or `toc`'s) and takes the fingerprint it found
  ([ReadJob](ReadJob.md) `fingerprint`): it reads nothing first and answers 202 at once, a job of the tape
  ([WriteJob](WriteJob.md) `queue(fingerprint)`). The look must be `OPEN` and of the tape object in the drive: the
  drive replaces it when it finds another tape (eject, load, a change the heartbeat sees). Otherwise 409: "the
  leading TOC of this tape is not read yet" (the heartbeat reads it, or `toc`), or the reason of a failed look. A
  write replaces the TOC, so its look is dropped and the heartbeat looks again after it. The source is scanned during
  the request, without the lock, so the drives go on and what it refuses comes back at once; then the rule is asked
  again under the lock and the job queued. 400 for the request itself: the body (a JSON object of its fields only,
  `source`, each field of its type; a misspelt `passphrase` would write the tape plain), the passphrase rules, a
  source that cannot be scanned or holds what is no regular file. 409 for what the tape or the drive says: the rule
  of `toc` (orders, its job runs), no usable tape, write protected, no files, they do not fit, a job of the tape runs
  (`JobBusy`).
- **`write` encrypts only with a passphrase, and checksums unless told not to.** Without a passphrase the tape is
  written unencrypted; with one in AES256CBC unless `encryption` names another mode. `checksum` is SHA256 unless
  named; `NONE` is allowed and leaves the files of a restore unchecked. Nothing is required by law: a host with a weak
  CPU may skip both. A mode without a passphrase or `NONE` with one is 400; names count in any case, `null` is a
  field not given. The command line keeps its own default, AES256CBC ([WriteJob](WriteJob.md)).
- **`restore` continues the look of the drive as well** and needs only the target and the passphrase: the rest is in
  the TOC the look kept. A new job starts from it ([ReadJob](ReadJob.md) `after()`), so the look stays `OPEN` for the
  next request; nothing is read from the tape before the job runs. The header says whether the tape is encrypted
  (`body_cipher`): 400 for the body (as for `write`), without a passphrase for an encrypted tape, with one for a
  plain tape, and for a wrong one (it does not open the kept TOC). 409 for the rule of `write` (no look of this tape,
  a failed one, orders, its job runs), a blank tape or one whose write failed, the target (a file exists, too small,
  cannot be made), a job of the tape. All of it is answered at once and queues nothing. `validate: false` restores
  without comparing a checksum, as asked: a request that knows better is taken; the trailing TOC still decides, and
  the job says so. The target files are made empty under the lock, before the job is queued.
- **`format` and `benchmark` need no look and ask for nothing.** Both destroy what is on the tape, and whoever asks
  for them has decided: there is no confirmation, a client asks the operator. Their rule is that of `toc`: 409 while
  the drive has orders or its last job runs, without a usable tape (`requireTape()`), for a write protected one, and
  while a job of the drive runs that is no step of it (`JobBusy`, the check of a look). Else a job of the drive,
  answered at once: [FormatJob](FormatJob.md) writes the `BLANK` TOC, [BlockSizeBenchmark](BlockSizeBenchmark.md)
  measures; both are lists of their drive (`Job.DriveCaller()`), so the drives work side by side. Both drop the look
  of the drive, so the heartbeat reads the TOC again after them: a format leaves an `OPEN` look with a `BLANK` header,
  and a write can follow; a benchmark a `FAILED` one, the tape needs a format. `benchmark` takes an optional body:
  `seconds` (a whole number above 0, 120 if not given) and `blocksizes` (a non-empty list of whole numbers above 0,
  in KiB; all candidates if not given); anything else in it is 400, a request without a body takes the defaults.
- **`cancel` and `abort` end the job of the drive**: the last request of a client while it runs, else the
  heartbeat's look. Answered at once (202), 409 without a job that runs; `job` shows it end `CANCELLED` or `ABORTED`.
  The jobs decide what that means ([WriteJob](WriteJob.md), [ReadJob](ReadJob.md), [FormatJob](FormatJob.md),
  [BlockSizeBenchmark](BlockSizeBenchmark.md)); an abort also ends a cancel that hangs. A look that was ended is not
  read again by the heartbeat: a `write` after it is refused with "toc reads it again".

## How it works

| Method | Path | Answer |
|--------|------|--------|
| `greeter()` | `GET /` | 200, `THIS IS A TBKD BACKEND!` |
| `heartbeat()` | `GET /host` | 200, empty |
| `version()` | `GET /host/version` | `{"name": "tbkd", "version": "4.0.0", "word": 16384}` |
| `status()` | `GET /host/status` | `timestamp`, `hostname`, `host_uuid`, `ip_addr`, `uptime`, `cpu_by_core`, `thread_count`, `thread_limit`, `mem`, `load`, `tape_drives`, `mounts`, `jobs`, `errors`, `last_response` |
| `drives()` | `GET /host/drives` | `timestamp`, `tape_drives` (`null` where a drive is gone), `messages`; 204 without drives and without errors |
| `drive(index)` | `GET /host/drives/<drive>` | `timestamp`, `tape_drive`: the drive as it is now, with `toc`; 404 for an unknown or gone drive |
| `rewind(index)`, `eject(index)`, `load(index)` | `POST /host/drives/<drive>/rewind`, `eject`, `load` | 202, queued; 409 with the reason |
| `reservation(index, reserve)` | `POST /host/drives/<drive>/release`, `reserve` | 200; 409 while the drive has orders, or with the reason it refused |
| `toc(index)` | `POST /host/drives/<drive>/toc` | 202, queued; 409 with the reason |
| `write(index, body)` | `POST /host/drives/<drive>/write` `{source, passphrase, encryption, checksum, eject}` | 202, queued; 400 for the request, 409 with the reason |
| `restore(index, body)` | `POST /host/drives/<drive>/restore` `{target, passphrase, validate}` | 202, queued; 400 for the request and the passphrase, 409 with the reason |
| `format(index)` | `POST /host/drives/<drive>/format`, no body | 202, queued; 409 with the reason |
| `benchmark(index, body)` | `POST /host/drives/<drive>/benchmark` `{seconds, blocksizes}`, both optional | 202, queued; 400 for the body, 409 with the reason |
| `job(index)` | `GET /host/drives/<drive>/job` | `timestamp`, `request` (`toc`, `write`, `restore`, `format`, `benchmark`), `job` ([ReadJob](ReadJob.md) `_asdict()`: `runlist`, `state`, `drive`, `target`, `validate`, `header`, `messages`, `files`; [WriteJob](WriteJob.md): `runlist`, `state`, `source`, `encryption`, `checksum`, `fingerprint`, `drive`, `messages`, `files`; [FormatJob](FormatJob.md): `runlist`, `state`, `drive`, `fingerprint`, `header`, `messages`; [BlockSizeBenchmark](BlockSizeBenchmark.md): `runlist`, `state`, `drive`, `ideal_mib_s`, `bytes_per_candidate`, `results`, `blocksize`, `note`; each of them last `steps`, its entries with their parents and progress, read under `Job.lock`); 204 without a request |
| `end(index, abort)` | `POST /host/drives/<drive>/cancel`, `abort` | 202, the job ends; 409 without a job that runs |
| `mounts()` | `GET /host/mounts` | `timestamp`, `mounts` without `tmpfs`, `devtmpfs`, `efivarfs` |
| `jobs()` | `GET /host/jobs` | the registry by caller, as it is now |
| `errors()`, `deleteErrors()`, `deleteError(id)` | `GET`, `DELETE /host/errors[/<id>]` | the error archive; 404 for an unknown id |
| `setThreadlimit(n)` | `POST /host/threadlimit/<n>` | 400 unless 1 ≤ n ≤ CPU count |
| `log(after)` | `GET /host/log?after=<n>` | the kept log entries; 400 if `after` is no number |
| `debug()` | `GET /host/debug` | 418; with `Host.DEBUG` set, the place to try something out |

`Host(machine_id, pool, tocDir)`: the machine id file, what finds the drives (the tests hand in a fake pool), and
the TOC library, which `start()` creates. `beat()` is one heartbeat; `start()` / `stop()` run them in a thread.
`requests` holds the last request of a client for each drive and its job, `looks` the last look at the TOC of
its tape, both by the id of the drive.

## TODO

The rest of the drive control through the API:

1. The steps of a job ask the drive first, as the operator's steps do ([TapeDrive](TapeDrive.md)).
2. A released drive: it still takes rewind, eject, load, toc, format and benchmark, and the heartbeat still asks it
   (it does not read its TOC). Leave it alone until `reserve`, so a `dd` by hand works while tbkd runs.
3. A client cannot tell that tbkd restarted and the indices of the drives may be new: the start of tbkd in the status.
4. After an abort of a write the look says `OPEN` with the plan (`IDLE`): a restore is taken and fails only at the
   end. The trailing TOC is missing, which the look does not read.

Besides:

- Decrypting and importing a TOC through the API.
- The machine id file as a command line argument; the heartbeat interval through the API.
- A tape swapped between two beats that looks the same keeps the old chip data and the old look until a job asks.
  A `write` after the look at the tape before it would give it that fingerprint: the write does not read the
  leading TOC again.
- The benchmark inside the format, its pick in the header of the `BLANK` TOC, and `write` taking the block size from
  that header ([BlockSizeBenchmark](BlockSizeBenchmark.md)).
- The reasons in the answers come from several modules in their own style: `Tape.refusal()` begins with a capital
  ("No tape in the drive"), `Folder` puts `[ERROR]` in front ("Write refused: [ERROR] Scanning ..."). One style.
- From the API diagrams ([findings](../api.md#findings)): 1, `Job.lock` is held while the drive answers; 5, rewind,
  eject and load as one method (toc is a fourth with its own rule); 6, `Occupied()` checked once; 10, the name of
  `heartbeat()`.

## Tests

[UT_Host](../tests/UT_Host.md); through HTTP in [UT_Tbkd](../tests/UT_Tbkd.md).
