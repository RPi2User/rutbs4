# Job

`backend/Job.py` is the batch system of the backend. It is the only place that starts a `Command`
on the host. A `Command` describes a process and observes it; `Job` wraps it in an `Entry`, decides
when it runs, and takes over the result.

There is **one queue for the whole host** (`Job.queue`), so the thread limit holds no matter how many
requests are queued. System commands that cannot wait live in a second list (`Job.urgent`). Both are
shown by `Job.Registry()`; `Job.Get()` and `Job.Wait()` find an id in either. Several requests can be
in the registry at once, for example one per drive; `Entry.drive` tells them apart (`Job.Registry(drive=)`).

## Callers, results and errors

Every job list (`runlist`) belongs to a caller, `Entry.caller`. `Job.NewList(caller, runlist="")` claims the next list of a
caller: it removes the finished entries of that caller and returns the runlist id; while an entry of the caller is not
finished it raises `JobBusy`. Who shares a caller holds `Job.lock` from the claim until its entries are added.

| Caller | Who claims it |
|--------|---------------|
| fingerprint of the tape | `WriteJob.queue()`, `ReadJob.queue()` |
| `Job.host` | `ReadJob.open()`, `Fingerprint.format()`, the benchmark |
| `Job.PollCaller()` (`<host>/poll`) | nobody claims it: every entry without a runlist and every urgent one. `Job.Recycle()` removes its finished entries, the heartbeat calls it |

An entry whose runlist nobody claimed has the caller `""` and stays until `Flush()`. Only finished entries are removed, and
none that another entry still waits for. `Job.Run()` and `Job.Wait()` hold their entries, so a removal does not disturb them.

When all entries of a list are finished and one is `FAILED` or `KILLED`, the list goes into `Job.errors` (`ErrorArchive`),
once. The same failure (caller, action, affects, exit code, message) counts up. `Job.Errors()` lists, `Job.Forget(id="")` deletes.
`Job.Lists()` is the registry by caller, `Job.Summary()` the same without the entries.

## Entry

`Job.Add(cmd, ...)` returns the id of the new `Entry`.

| Argument     | Meaning                                                                             |
|--------------|-------------------------------------------------------------------------------------|
| `cmd`        | The `Command`, not started yet. The same object is never queued twice                |
| `tape`       | Drive id if the command uses a drive, `""` for CPU and disk work                     |
| `drive`      | Drive id (its wwid) of the request the entry belongs to, also for checksum, encryption and closing steps. A tape entry belongs to its own drive, so `tape` also sets `drive` |
| `dependsOn`  | Id of one parent that must be `COMPLETED` first                                      |
| `waitFor`    | Ids of further parents (a barrier, e.g. "all checksums are done"). A closing step (`always`) waits for them to end, however they ended |
| `runlist`    | Id of the request the entry belongs to (one write, one restore)                      |
| `always`     | Closing step (final TOC, rewind): runs even if its runlist was aborted               |
| `prepare`    | Called right before the start, e.g. to make the final TOC. If it raises, the entry is `FAILED` and the command never ran |
| `then`       | Called once after the command `COMPLETED`, e.g. to keep a copy of a TOC that is on the tape now. If it raises, that is logged and changes nothing |
| `urgent`     | See "Urgent entries"                                                                 |

Parents must be added before their children, so the queue is always in dependency order and a single
pass over it resolves the whole tree. An unknown parent raises `LookupError`.

## States

```mermaid
stateDiagram-v2
    [*] --> WAITING_FOR_PARENT: has parents
    [*] --> READY4EXEC: no parent
    WAITING_FOR_PARENT --> READY4EXEC: all parents COMPLETED
    WAITING_FOR_PARENT --> FAILED: a parent FAILED or KILLED
    READY4EXEC --> RUNNING: slot free, drive free
    READY4EXEC --> FAILED: prepare raised, runlist aborted
    RUNNING --> COMPLETED: exit code 0
    RUNNING --> FAILED: exit code not 0
    RUNNING --> KILLED: urgent only, deadline over
```

`COMPLETED`, `FAILED` and `KILLED` are final (`Job.FINISHED`).

## Runlist

All entries of one request share a runlist id. If one fails, every entry of that runlist that has not
started yet fails as well; running ones finish. Entries with `always=True` still run. Other runlists
are not affected. `Job.Failed(runlist)` tells whether an entry of the runlist failed (closing steps do
not count).

## Scheduling

`Job.Refresh()` is one tick: it updates the states, then starts what may start. In this order:

1. **Tape entries.** A drive works strictly in queue order, one entry at a time, so the order on the
   tape is known before anything is written. Drives are not limited by `Job.limit`.
2. **Entries that feed a tape** (checksum, encryption before a write).
3. **Everything else** (decrypt, verify after the tape).

The three classes are fixed, a request has no priority of its own. Within a class it is first come, first serve. A drive that waits for its data is fed alone (only what its oldest Entry needs is started) until it runs, so later work does not take the disk away from the one it waits for. CPU and disk work is limited by `Job.limit`
(default: the number of cores); every running entry without a drive takes one slot.

Who ticks: `Job.Work()` starts a thread that calls `Refresh()` every 500 ms (it does not start by
itself). `Job.Wait(ids, timeoutSec)` blocks until the entries are finished and ticks by itself, so it
works with or without the thread. `Job.Stop()` stops the thread.

## Journal

The journal is written with `Log` in the domain `JOB` (not the urgent system commands, they are DEBUG: `TBKD_LOG=JOB=DEBUG`). The
command line programs write it to STDERR, under systemd it lands in the journal. Every `Entry` has an `action` and what it
`affects` (`Job.Add(action=, affects=)`): for a file the phase and its `relPath`, for the drive `WRITE`, `REWIND`, ... and the file,
TOC or drive. Without them the `Command` says both (`RUN` and the first 100 characters of the command, or the name of a call).

    2026-11-29 18:02:11.345 INFO    JOB   START TAPE                   WRITE first TOC
    2026-11-29 18:02:11.402 INFO    JOB   END   TAPE COMPLETED    0.1s WRITE first TOC
    2026-11-29 18:02:11.410 INFO    JOB   START CPU                    CKSUM_CALC d03/f00003_5368709120.bin
    2026-11-29 18:07:44.980 INFO    JOB   END   CPU  COMPLETED  333.6s CKSUM_CALC d03/f00003_5368709120.bin

An Entry that failed ends with level ERROR, a killed one is a WARNING. Its exit code, messages and the last line of its STDERR
follow on lines of their own, in the second column:

    2026-11-29 18:07:45.120 ERROR   JOB   END   TAPE FAILED       0.1s WRITE d03/f00003_5368709120.bin
    2026-11-29 18:07:45.120 ERROR   JOB                                exit code 1
    2026-11-29 18:07:45.120 ERROR   JOB                                STDERR: dd: error writing '/dev/nst0': Input/output error

In `GET /host/log` this is one entry, its fields apart (nothing has to be cut out of a text, see `LogEntry` in
[Log.py](../backend/Log.py)):

```json
{"number": 1796088787034, "time": "2026-11-29T18:07:45.120+01:00", "domain": "JOB", "level": "ERROR",
 "action": "WRITE", "affects": "d03/f00003_5368709120.bin", "event": "END", "state": "FAILED", "elapsed_ms": 100,
 "job": {"id": "dc1fc19a-...", "drive": "naa.5000000000000000", "kind": "TAPE"}, "exit_code": 1,
 "stderr": "dd: error writing '/dev/nst0': Input/output error"}
```

A `prepare` or a start that fails is an `END` without time and exit code, a failure of what follows a step is a `THEN` (both
ERROR). Also written: a runlist that is aborted, `Flush` that kills what runs, every change of the state of the Job (INFO), and
with DEBUG every `Add` (`QUEUE`).

The time is to the millisecond. Lines of a start and an end that overlap in time are what ran at the same time: the checksums of
the next files, next to the write of the current one.

### Measured on 2026-11-29: 18 files, 50 GiB, LTO-3, 2 threads, a single HDD as source and target

The charts are made from the journal (`journal_to_gantt.py`), the time starts at 0, the files are numbered by their order on the tape
(1 = 20 GiB, 2 and 3 = 5 GiB, 4 to 8 = 2 GiB, 9 to 18 = 1 GiB).

**Write**, 16 min 32 s: the tape waits 2 min 12 s for the checksum of file 1, which runs alone. From then on the drive is never idle
(0 s of gaps between the files) and at most two checksums run next to it. The 20 GiB file goes at 79.7 MB/s, the native rate of the LTO-3.

```mermaid
gantt
    title Write, 18 files 50 GiB, LTO-3, 2 threads, one HDD
    dateFormat HH:mm:ss
    axisFormat %H:%M
    section TAPE
    rewind :00:00:00, 00:00:01
    read :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    write first toc :00:00:00, 00:00:02
    write file 1 :00:02:12, 00:06:42
    write file 2 :00:06:42, 00:07:51
    write file 3 :00:07:51, 00:09:12
    write file 4 :00:09:12, 00:09:44
    write file 5 :00:09:44, 00:10:20
    write file 6 :00:10:20, 00:10:52
    write file 7 :00:10:52, 00:11:29
    write file 8 :00:11:29, 00:12:01
    write file 9 :00:12:01, 00:12:21
    write file 10 :00:12:21, 00:12:40
    write file 11 :00:12:40, 00:13:03
    write file 12 :00:13:03, 00:13:26
    write file 13 :00:13:26, 00:13:45
    write file 14 :00:13:45, 00:14:09
    write file 15 :00:14:09, 00:14:32
    write file 16 :00:14:32, 00:14:51
    write file 17 :00:14:51, 00:15:08
    write file 18 :00:15:08, 00:15:27
    write last toc :00:15:27, 00:15:29
    rewind :00:15:29, 00:16:13
    eject :00:16:13, 00:16:32
    section CPU
    checksum file 1 :00:00:00, 00:02:12
    checksum file 2 :00:02:12, 00:04:07
    checksum file 3 :00:02:12, 00:04:00
    checksum file 4 :00:04:00, 00:04:49
    checksum file 5 :00:04:07, 00:04:47
    checksum file 6 :00:04:47, 00:05:34
    checksum file 7 :00:04:49, 00:05:27
    checksum file 8 :00:05:27, 00:06:04
    checksum file 9 :00:05:34, 00:05:53
    checksum file 10 :00:05:53, 00:06:15
    checksum file 11 :00:06:04, 00:06:23
    checksum file 12 :00:06:15, 00:06:31
    checksum file 13 :00:06:23, 00:06:42
    checksum file 14 :00:06:31, 00:06:46
    checksum file 15 :00:06:42, 00:07:03
    checksum file 16 :00:06:46, 00:07:02
    checksum file 17 :00:07:02, 00:07:23
    checksum file 18 :00:07:03, 00:07:22
```

**Restore**, 15 min 41 s, the checksum is made in the pipe while the tape is read (`... | tee file | openssl sha256 -r`): the tape reads
without a gap (20 GiB in 4 min 40 s, 77 MB/s), the compare after the last TOC reads nothing, the bars at the end are only that. Only the tape step
touches the disk, one stream at a time. The first restore of this tape read every file a second time after the tape
(a validation by `openssl` on the file, 47 min 20 s, two readers on one HDD at 44 and 37 MB/s). The bars at the begin that last a second are the
first TOC and the rewinds.

```mermaid
gantt
    title Restore, 50 GiB, 2 threads, checksum in the stream
    dateFormat HH:mm:ss
    axisFormat %H:%M
    section TAPE
    rewind :00:00:00, 00:00:01
    read :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    rewind :00:00:00, 00:00:01
    read :00:00:00, 00:00:01
    read file 1 :00:00:00, 00:04:40
    read file 2 :00:04:40, 00:06:06
    read file 3 :00:06:06, 00:07:32
    read file 4 :00:07:32, 00:08:18
    read file 5 :00:08:18, 00:09:02
    read file 6 :00:09:02, 00:09:47
    read file 7 :00:09:47, 00:10:32
    read file 8 :00:10:32, 00:11:16
    read file 9 :00:11:16, 00:11:39
    read file 10 :00:11:39, 00:12:01
    read file 11 :00:12:01, 00:12:23
    read file 12 :00:12:23, 00:12:45
    read file 13 :00:12:45, 00:13:07
    read file 14 :00:13:07, 00:13:29
    read file 15 :00:13:29, 00:13:51
    read file 16 :00:13:51, 00:14:13
    read file 17 :00:14:13, 00:14:35
    read file 18 :00:14:35, 00:14:59
    read :00:14:59, 00:15:00
    rewind :00:14:59, 00:15:40
    section CPU
    true :00:14:59, 00:15:00
    validate file 1 :00:14:59, 00:15:00
    validate file 2 :00:14:59, 00:15:00
    validate file 3 :00:14:59, 00:15:00
    validate file 4 :00:14:59, 00:15:00
    validate file 5 :00:14:59, 00:15:00
    validate file 6 :00:14:59, 00:15:00
    validate file 7 :00:14:59, 00:15:00
    validate file 8 :00:14:59, 00:15:00
    validate file 9 :00:14:59, 00:15:00
    validate file 10 :00:14:59, 00:15:00
    validate file 11 :00:14:59, 00:15:00
    validate file 12 :00:14:59, 00:15:00
    validate file 13 :00:14:59, 00:15:00
    validate file 14 :00:14:59, 00:15:00
    validate file 15 :00:14:59, 00:15:00
    validate file 16 :00:14:59, 00:15:00
    validate file 17 :00:14:59, 00:15:00
    validate file 18 :00:14:59, 00:15:00
    true :00:15:40, 00:15:41
```

## Urgent entries (system commands)

For small requests that must not wait for a slot: a few random bytes, `stat`, `findmnt`, a SCSI query.
They are not meant for the regular case.

- `Job.Add(cmd, urgent=True, deadlineMs=2000)` starts the command at once, in the caller's thread
  (the `Entry` constructor does it, `startAfterCreate`). `Job.Run(cmd, deadlineMs)` adds and waits and
  returns the finished `Command`.
- An urgent entry stands alone: no drive, parent, runlist or `prepare`. It takes no slot and never goes
  through the queue, so it can be used in constructors and in `prepare` hooks (they run under the Job lock).
- The deadline is wall-clock time. Whoever looks at the entry (`Job.Get()`, `Job.Refresh()`) enforces it:
  SIGTERM, 100 ms later SIGKILL, 100 ms later the entry is given up. State `KILLED`, `Command.killed`
  is set, `status_msg` says why. A process in uninterruptible sleep survives SIGKILL; `Job` does not wait for it.
- Deadlines: 2 s by default; 60 s for the `find` of a `Folder` and for the TOC cipher. Nothing about a tape drive is urgent.
- `Job.urgent` keeps the last 200 finished entries (`Job.URGENT_KEEP`).

## What Job does not do

- A queued command has no deadline. Stopping a running job is a matter of the API (cancel, abort; DESIGN.md), not of the queue.
- Nothing is stored. The registry and the error archive live in memory, see "Callers, results and errors".
  `Job.Flush()` removes by hand: `killRunning=True` kills and removes everything, `False` removes the finished entries only;
  `drive=` limits it to the entries of one drive.
- It does not know what a command means. Drive state and tape order are the business of `TapeDrive` and the jobs on top.

## Typical flow: write one file

```python
c = Job.Add(Command("openssl sha256 -r a"), runlist="w1")
e = Job.Add(Command("openssl aes-256-cbc ..."), runlist="w1", dependsOn=c)
w = Job.Add(Command("dd ... of=/dev/nst0"), runlist="w1", tape="drive-id", dependsOn=e)
Job.Work()
Job.Wait([w])
```

With a thread limit of 2 and four entries A, B (depends on A), C, D, the ticks look like this:

| Tick | Running | Why                                                    |
|------|---------|--------------------------------------------------------|
| 1    | A, C    | Both are ready, two slots; B waits for A, D has no slot |
| 2    | B, C    | A completed, B takes its slot                           |
| 3    | B, D    | C completed, D takes its slot                           |
| 4    | D       | B completed                                             |
