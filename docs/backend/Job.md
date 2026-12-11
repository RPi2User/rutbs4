# Job

`backend/Job.py`: the batch system of the host. `Job` (static), `Entry`, `EntryState`, `JobBusy`, `JobStop`, `JobScheduler`.

## Purpose

`Job` is the only place that starts a `Command`. It decides when a command may run, enforces the thread limit for the
whole host, keeps a drive working strictly in order, propagates failures, and keeps results and errors until somebody
has asked for them. The objects above it (`File`, `TapeDrive`, the jobs) only build commands and read their entries.

## Design

- **One queue for the whole host.** The thread limit (`Job.limit`, default: the CPU count; the command line programs
  set 4) holds however many requests are queued. Drives are not counted against it.
- **A drive runs one entry at a time, strictly in the order of `Add()`.** Only the oldest unfinished entry of a drive
  may start. So the order of the files on tape is fixed when the job is queued, independent of how long a checksum
  takes. A drive is identified by `TapeDrive.id` (its wwid), so both paths of a dual-ported drive share one queue.
- **Parents are added before their children.** The queue is always in dependency order, and one pass resolves the
  whole tree, failures included.
- **Three fixed priority classes:** tape entries, entries that feed a tape entry (directly or not), everything
  else. First come, first served within a class. A request has no priority of its own.
- **A drive that waits for its data is fed alone.** While a drive has no data stream running and its first waiting
  entry waits for parents, only those parents (and their ancestors) may start. Otherwise the checksums of later
  files would take the disk away from the file the drive waits for. Once the stream runs, everything runs in
  parallel again. A rewind or a TOC is not a data stream; an entry with a known `filesize` is.
- **A runlist is one request.** If one of its entries fails or is killed, every entry of the runlist that has not
  started fails as well. Entries marked `always` are closing steps (trailing TOC, rewind) and still run.
- **Urgent entries for small system commands** (`stat`, `findmnt`, `find`, the TOC cipher, questions to a drive):
  started at once in the caller's thread, outside the queue and the thread limit, with a deadline (default 2 s).
  They stand alone (no drive, parent, runlist, `prepare`, `then`), so they can be used inside constructors and
  `prepare` hooks, which run under the job lock. Nothing that moves a tape is urgent.
- **Deadlines kill.** An urgent entry always has one, a queued entry only if given (`TapeDrive` gives rewind and eject
  10 minutes, a load 5, so a hung drive does not hold its queue for ever). Past the deadline the command is
  killed and the entry is `KILLED`, which aborts its runlist like a failure.
- **A request ends a job by its entries** (`Cancel()`): what waits never runs, what runs is asked to end (SIGTERM)
  and killed if it does not; a call (rewind, eject, the chip) cannot be interrupted and is waited for. The job hands
  in the entries it keeps, so one that was flushed unfinished ends as well. The closing steps it names in `keep` still
  run (a cancel), none for an abort. The ended entries are `FAILED` with the reason in `error` and `ended` set: their
  `END` is a WARNING, the drive does not take them over as its failure, and the list gets no `ABORT` line, `CANCEL`
  says what was ended and what was kept.
- **A check ends its job on purpose** by raising `JobStop` in its `prepare` hook (a write that finds another tape):
  the entry is `FAILED` and `ended`, with the reason in `error` and in a WARNING; what depends on it never runs, the
  closing steps do. No ERROR, no `ABORT` line.
- **Every list has a caller, and results live until the caller asks for something new.**

  | Caller | Lists |
  |--------|-------|
  | the fingerprint of a tape | write and restore of that tape. There is no tape job without a fingerprint |
  | `Job.host` (the machine id) | jobs of the host as a whole; none today, it is the start of the two callers below |
  | `Job.DriveCaller(drive)` (`<host>/<drive id>`) | the look at the TOC of the tape in that drive, its format and its block size benchmark: the fingerprint is not known yet, or is made by the job, and the drives work side by side |
  | `Job.PollCaller()` (`<host>/poll`) | what the host asks on its own: entries without runlist, every urgent entry |

  `NewList(caller)` removes the finished entries of that caller and returns a new runlist id; while an entry of the
  caller is unfinished it raises `JobBusy` (the REST answer will be 409). The heartbeat clears the poll caller with
  `Recycle()`. An entry that another one still waits for is never removed.
- **Failed lists go to the error archive** ([ErrorArchive](ErrorArchive.md)), once, when all their entries have
  finished.
- **Nothing is stored on disk.** No database: the backend is restarted only outside backup jobs, and a job
  interrupted by a restart has failed anyway.
- **Entries are found by id** (`Job.index`). Queueing used to search the queue for every parent and was cubic:
  400 files took 6 s. A folder of 10 000 files is now queued in 0.3 s.

## How it works

`Job.Add(cmd, ...)` returns the id of a new `Entry`:

| Argument | Meaning |
|----------|---------|
| `tape` | id of the drive the command uses; the entry runs in that drive's order |
| `drive` | id of the drive whose request the entry belongs to (also checksums and closing steps); `tape` sets it |
| `dependsOn` | one parent that must be `COMPLETED` |
| `waitFor` | further parents (a barrier). A closing step only waits for them to end, however they ended |
| `runlist` | the request the entry belongs to |
| `always` | closing step, runs after an abort of its runlist |
| `prepare` | called right before the start (a TOC is sealed there). If it raises, the entry fails and the command never runs; `JobStop` ends the job on purpose |
| `then` | called once after `COMPLETED` (a TOC goes into the library). If it raises, that is logged and changes nothing |
| `urgent`, `deadlineMs` | see above |
| `action`, `affects` | what the entry does to what, for the log and the registry; else `Command.describe()` |

```mermaid
stateDiagram-v2
    [*] --> WAITING_FOR_PARENT: has parents
    [*] --> READY4EXEC: no parent
    [*] --> RUNNING: urgent
    WAITING_FOR_PARENT --> READY4EXEC: all parents COMPLETED
    WAITING_FOR_PARENT --> FAILED: a parent FAILED or KILLED, runlist aborted
    READY4EXEC --> RUNNING: slot and drive free
    READY4EXEC --> FAILED: prepare raised, start failed, runlist aborted
    RUNNING --> COMPLETED: exit code 0
    RUNNING --> FAILED: exit code not 0
    RUNNING --> KILLED: deadline over
```

One tick, `Refresh()`: take over the results of running and urgent entries (and enforce deadlines), resolve the
parents, abort runlists, start what may start, archive finished failed lists. `Work()` runs a `JobScheduler` thread
that ticks every 500 ms; it survives an exception in a tick and keeps it in `error`. `Wait(ids)` ticks by itself, so
it works with or without the thread. `Run(cmd)` adds an urgent entry and waits for it.

| Other members | |
|---------------|---|
| `Get(id)` | the entry; also enforces the deadline of an urgent one |
| `Failed(runlist)` | an entry of the runlist failed (closing steps do not count) |
| `Occupied(drive)` | an entry of the drive waits or runs; then nobody may open the device (one open at a time) |
| `Orders(drive)` | those entries, in queue order, whoever queued them: the state of the drive ([TapeDrive](TapeDrive.md)) |
| `Flushed(entry)` | a kept entry left the registry unfinished: it never ends. Who keeps an `Entry` (a drive, a file, a job) skips it; a finished one may leave, its result still counts |
| `Lists()`, `Summary()` | the registry by caller, with or without the entries (`GET /host/jobs`, status) |
| `Errors()`, `Forget(id)` | the error archive |
| `Cancel(entries, keep, why)` | end the entries of a job on request, see above |
| `Flush(killRunning, drive)` | kill and remove everything, or remove what is finished; optionally one drive only |
| `KillAtExit()` | for command line programs: exit, SIGTERM and SIGHUP kill what they started |

**The journal.** Every queued entry writes a `START` and an `END` entry in the log domain `JOB`, with its kind
(`TAPE`, `CPU`, or `SYS` for urgent entries, which are DEBUG). A failed entry is an ERROR with its exit code and the
last line of its STDERR, a killed one and one ended on purpose a WARNING. Lines that overlap in time ran at the same time:

```
2026-11-29 18:02:11.410 INFO    JOB   START CPU                    CKSUM_CALC d03/f00003.bin
2026-11-29 18:07:44.980 INFO    JOB   END   CPU  COMPLETED  333.6s CKSUM_CALC d03/f00003.bin
2026-11-29 18:07:45.120 ERROR   JOB   END   TAPE FAILED       0.1s WRITE d03/f00003.bin
                                                                   exit code 1
                                                                   STDERR: dd: error writing '/dev/nst0': Input/output error
```

[journal_to_gantt.py](../journal_to_gantt.md) turns these lines into a chart; measured writes and restores with 2 and
4 threads are in [research/concurrency.md](../research/concurrency.md).

## TODO

- `JobState` (`EMPTY`, `IDLE`, `WORKING`) is only logged; nothing reads it.
- From the API diagrams ([findings](../api.md#findings)): 4, `Lists()` and `Errors()` repeat what `Refresh()` does
  every tick.

## Tests

[UT_Job](../tests/UT_Job.md); urgent entries and deadlines also in [UT_Command](../tests/UT_Command.md).
