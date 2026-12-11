# REST API, path by path

Every path of [tbkd](tbkd.md) as a sequence diagram, from the request down to the kernel and back. The diagrams
show every hop the code makes, so a path that does more than it needs to is visible by its length. Swagger at
`/apidocs/` describes the request and the answers; this page describes what happens in between.

A new or changed path gets its diagram here in the same commit: copy the diagram of the closest path and keep to the
legend. What the diagrams show about the code is in [Findings](#findings).

## Legend

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Objects
        participant D as TapeDrive
    end
    box transparent Execution
        participant J as Job
        participant S as JobScheduler
        participant IO as TD_Ioctl
        participant L as Log
    end
    box transparent Kernel
        participant K as st driver and drive
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. A grey frame is one phase, its note names it
        rect rgba(80,170,80,0.25)
            Note over C,H: green: the REST request and its answer
            activate C
            C->>T: the request
            activate T
                T->>H: method(drive)
                activate H
                    H-->>T: dashed: an answer off the happy path, where it arises
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,K: 2. Work under the lock
        rect rgba(250,150,50,0.25)
            Note over H,J: orange: Job.lock is held
                    H->>D: a call
                    activate D
                        rect rgba(130,100,160,0.3)
                            Note over D,K: purple: the drive is asked
                            D->>+IO: ask status()
                            IO->>+K: MTIOCGET
                            K->>-IO: the answer
                            IO-->>D: no answer within 2 s
                            IO->>-D: solid: the answer on the happy path
                        end
                    deactivate D
        end
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 3. The answer
        rect rgba(80,170,80,0.25)
                    H->>T: the good answer
                deactivate H
                T->>L: REST entry, before the answer goes out
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
    rect rgba(128,128,128,0.12)
        Note over S,K: 4. Later
        rect rgba(10,140,210,0.22)
            Note over S,K: blue: later, in another thread
            activate S
            S->>J: Refresh()
            deactivate S
        end
    end
```

- **Solid arrows trace the happy path**, dashed ones everything off it: a refusal, an error, its log entry, a
  question that is not asked. A dashed arrow is drawn where it arises; the happy path goes on below it.
- **A bar** runs from the call of a participant to its good answer: it shows who serves the happy path, and for how
  long. A long `Host` bar over orange and purple is a request that holds `Job.lock` while it waits for the drive.
- **Colors:**

  | Color | `rect` | Meaning |
  |-------|--------|---------|
  | grey frame | `rgba(128,128,128,0.12)` | one phase of the path, its note names it |
  | green | `rgba(80,170,80,0.25)` | the REST request and its answer |
  | orange | `rgba(250,150,50,0.25)` | `Job.lock` is held: the scheduler starts nothing, on no drive, and every request that needs the lock waits |
  | purple | `rgba(130,100,160,0.3)` | the drive is asked or works |
  | blue | `rgba(10,140,210,0.22)` | later, in another thread: the scheduler, or whoever looks at the drive next |

  Every color prints as it shows: opaque, on white and in each overlap used here it lies inside the CMYK gamut
  (SWOP profile, ΔE2000 below 1.5). A new color is checked the same way.
- **Participants** are grouped by the layers of [architecture.md](architecture.md). A step is named by its diagram and
  phase, e.g. rewind, phase 2.
- **ask:** `TapeDrive._ask()`, one question to the drive. It is an urgent entry of `Job` (caller `host/poll`), runs
  in a `CallCommand` thread and is given up after 2 s (`ASK_TIMEOUT`). It is never made while the drive has orders.
  [One ask, in full](#one-ask-in-full) shows the mechanism; the other diagrams draw it from `TapeDrive` to `TD_Ioctl`.
- **(kept):** the answer is kept as `last_response` and shown in `GET /host/status`.
- `Job` logs every entry with QUEUE (DEBUG), START and END; the diagrams draw START and END of the drive steps.
- **First look:** every path that reads the snapshot (`Host._seen()`) or names a drive (`Host._drive()`) makes the
  first heartbeat itself if the heartbeat thread has not looked yet, or waits for it.
- Every request starts with Flask's `before_request` (the clock) and ends with `after_request`: one log entry in the
  domain `REST`, written before the answer goes out, DEBUG for a GET, INFO for a change, ERROR for a status of 500 or
  more. Flask answers by itself, without `Host`: 404 for a path it does not know (also a negative `{drive}` or
  `{count}`, `<int:...>` takes no sign), 500 with the traceback in the log if `Host` raises.

| Path | Host | Snapshot | Job.lock | Asks the drive | Queues | Kept |
|------|------|----------|----------|----------------|--------|------|
| heartbeat, every 30 s | `beat()` | makes it | yes | every idle drive | chip read of a new tape; the look at its TOC | |
| `GET /` | `greeter()` | | | | | yes |
| `GET /host` | `heartbeat()` | | | | | |
| `POST /host/threadlimit/{count}` | `setThreadlimit()` | | | | | yes |
| `GET /host/debug` | `debug()` | | | | | yes |
| `GET /host/status` | `status()` | reads | | | | |
| `GET /host/drives` | `drives()` | reads | | | | yes |
| `GET /host/drives/{drive}` | `drive()` | reads | yes | after a load | chip read after a load | 404 |
| `POST .../rewind`, `eject`, `load` | `rewind()`, `eject()`, `load()` | reads | yes | status, ready | the step; chip read of a new tape | yes |
| `POST .../release`, `reserve` | `reservation()` | reads | yes | release or reserve, reservation | | yes |
| `POST .../toc` | `toc()` | reads | yes | status, ready | rewind, read, rewind, check; the chip read anew | yes |
| `GET .../job` | `job()` | reads | | | | 404 |
| `POST .../write` | `write()` | reads | yes, twice; not while the source is scanned | status, ready | rewind, the first TOC read again and checked, rewind, first TOC, per file checksum and write, last TOC, rewind, eject; the chip read anew | yes |
| `POST .../restore` | `restore()` | reads | yes | | rewind, the first TOC read again and checked, per file read and checksum, last TOC, check, compare, rewind, close | yes |
| `POST .../format` | `format()` | reads | yes | status, ready | the chip read anew; rewind, BLANK TOC, rewind, check; the write of an empty chip | yes |
| `POST .../benchmark` | `benchmark()` | reads | yes | status, ready | the chip read anew; per block size rewind and write; rewind | yes |
| `POST .../cancel`, `abort` | `end()` | reads | yes | | a cancelled write: rewind, CANCELLED TOC, rewind | yes |
| `GET /host/mounts` | `mounts()` | reads | | | | yes |
| `GET /host/jobs` | `jobs()` | | yes | | | |
| `GET /host/errors` | `errors()` | | yes | | | |
| `DELETE /host/errors` | `deleteErrors()` | | yes | | | yes |
| `DELETE /host/errors/{error_id}` | `deleteError()` | | yes | | | yes |
| `GET /host/version` | `version()` | | | | | yes |
| `GET /host/log` | `log()` | | | | | |

## One ask, in full

```mermaid
sequenceDiagram
    box transparent Objects
        participant D as TapeDrive
    end
    box transparent Execution
        participant J as Job
        participant CC as CallCommand thread
        participant IO as TD_Ioctl
        participant L as Log
    end
    box transparent Kernel
        participant K as st driver and drive
    end
    rect rgba(128,128,128,0.12)
        Note over D,J: 1. Never while the drive has orders
        activate D
        D->>+J: Occupied(drive id)
        J-->>D: true: nothing is asked, a question between two dd makes the next one fail with EBUSY
        J->>-D: false
    end
    rect rgba(128,128,128,0.12)
        Note over D,K: 2. An urgent entry of host/poll, outside the queue and the thread limit
        D->>J: Run(CallCommand(question, nst), 2000 ms)
        activate J
            J->>J: Add(urgent)
            J->>L: JOB START (DEBUG)
            J->>CC: start()
            activate CC
                rect rgba(130,100,160,0.3)
                    CC->>+IO: question(nst)
                    IO->>+K: open O_RDONLY O_NONBLOCK, ioctl, close
                    K-->>IO: errno
                    K->>-IO: the answer
                    IO-->>CC: TD_Error with its exit code
                    IO->>-CC: the result
                end
            deactivate CC
    end
    rect rgba(128,128,128,0.12)
        Note over D,CC: 3. The asker waits, 2 s at most
            loop every 2 ms until the entry is finished, under Job.lock
                J->>CC: status()
            end
            J-->>J: 2 s are over: KILLED, the thread is given up and runs on until the drive answers
            J->>L: JOB END (DEBUG)
            J-->>D: failed: error = stderr, or no answer within 2 s
            D-->>L: TAPE ASK FAILED (WARNING), once per error, not for reservation and ready
            J->>D: the finished CallCommand with its result
        deactivate J
        deactivate D
    end
```

## The heartbeat

Not a path, but `status`, `drives` and `mounts` answer from what it saw, and the first request may make it. It also
reads the TOC of every tape it has not looked at, so `write` and `restore` need no `toc`.

```mermaid
sequenceDiagram
    box transparent Requests
        participant H as Host (heartbeat thread)
    end
    box transparent Objects
        participant P as TD_Pool
        participant D as TapeDrive (each)
        participant R as ReadJob
        participant TP as Tape
        participant CM as CartridgeMemory
    end
    box transparent Execution
        participant J as Job
        participant IO as TD_Ioctl
        participant L as Log
    end
    box transparent Kernel
        participant K as sysfs, st, sg, drive
        participant OS as host OS
    end
    activate H
    loop every 30 s (HEARTBEAT) until stop()
        H->>H: beat(): takes _beating, one look at a time
        rect rgba(128,128,128,0.12)
            Note over H,J: 1. Forget what the last beat asked: rewind, eject, load, chip reads, asks; the drives keep their steps
            rect rgba(250,150,50,0.25)
                H->>+J: Recycle(host/poll)
                J->>J: check the urgent entries, archive failed lists
                J->>J: drop the finished entries of host/poll
                deactivate J
            end
        end
        rect rgba(128,128,128,0.12)
            Note over H,K: 2. Search the drives (_gather)
            rect rgba(250,150,50,0.25)
                H->>P: TD_Pool() at the first beat, else gatherDrives()
                activate P
                    P->>+K: list scsi_tape/nst*, read wwid, vendor, model, scsi_generic
                    K->>-P: devices
                    P->>P: paths with one wwid are one drive, a drive keeps its index, a gone one leaves None
                    opt a drive that is new, or has other paths
                        P->>D: TapeDrive(paths, wwid, reserve=True)
                        activate D
                            rect rgba(130,100,160,0.3)
                                D->>+K: sysfs vendor, model
                                K->>-D: vendor, model
                                D->>+IO: ask serial()
                                IO->>+K: INQUIRY page 0x80
                                K->>-IO: serial number
                                IO->>-D: serial
                                D->>+IO: ask reservation()
                                IO->>+K: PR IN READ KEYS, READ RESERVATION
                                K->>-IO: keys, holder
                                IO->>-D: keys, holder, mine
                                D->>+IO: ask reserve(), then reservation()
                                IO->>+K: PR OUT REGISTER AND IGNORE, PR OUT RESERVE exclusive, PR IN
                                K-->>IO: RESERVATION CONFLICT: somebody else holds it
                                K->>-IO: GOOD, keys, holder
                                IO-->>D: RESERVED
                                D-->>L: TAPE RESERVE REFUSED (WARNING)
                                IO->>-D: reserved, mine
                                D->>L: TAPE RESERVE COMPLETED (INFO)
                                D->>+IO: ask status()
                                IO->>+K: MTIOCGET
                                K->>-IO: gstat, dsreg
                                IO->>-D: no tape, online, write protect, density
                                opt not online and a cartridge is in
                                    D->>+IO: ask ready()
                                    IO->>+K: TEST UNIT READY
                                    K->>-IO: sense
                                    IO->>-D: no medium, unloaded, or loading
                                end
                            end
                            D->>TP: Tape.of(status, sense)
                            opt ONLINE or WRITE_PROTECT
                                D->>CM: read()
                                CM->>J: Add(READ_ATTRIBUTES, tape = drive id), queued
                            end
                            D-->>P: the constructor raised
                            P-->>L: TAPE SETUP FAILED (ERROR), once, an ERROR message, no place yet or None at its old place
                            D->>L: TAPE FOUND (DEBUG)
                            D->>P: the drive, at the end of drives or at its old place
                        deactivate D
                    end
                    P-->>H: an exception, the search failed
                    H-->>L: TAPE SEARCH FAILED (ERROR), once, the known drives stay
                    P->>H: drives (None where gone), messages
                deactivate P
            end
        end
        loop each drive, a gone one (None) is skipped
            rect rgba(128,128,128,0.12)
                Note over H,K: 3. Ask every idle drive (_poll), read the TOC of a new tape (_lookAt), describe it (_describe)
                rect rgba(250,150,50,0.25)
                    H->>D: poll()
                    activate D
                        D->>D: refresh(): take over its finished steps, from the entries it keeps
                        opt a step finished since the last look
                            D->>TP: rewound(), loaded(), moved() or a new Tape
                        end
                        D->>+J: Orders(drive id)
                        J->>-D: what waits or runs for the drive, whoever queued it: the state
                        D-->>D: released: nothing is asked, the operator works with the drive
                        D->>+J: Occupied(drive id)
                        J-->>D: true: the drive has orders, nothing is asked
                        J->>-D: false
                        rect rgba(130,100,160,0.3)
                            opt serial unknown
                                D->>+K: sysfs vendor, model
                                K->>-D: vendor, model
                                D->>+IO: ask serial(), then reservation()
                                IO->>+K: INQUIRY page 0x80, PR IN
                                K->>-IO: serial number, keys, holder
                                IO->>-D: serial, reservation
                            end
                            D->>+IO: ask reservation()
                            IO->>+K: PR IN READ KEYS, READ RESERVATION
                            K->>-IO: keys, holder
                            IO->>-D: keys, holder, mine
                            opt nobody holds the drive and the operator did not release it
                                D->>+IO: ask reserve(), then reservation()
                                IO->>+K: PR OUT REGISTER AND IGNORE, PR OUT RESERVE, PR IN
                                K->>-IO: GOOD, keys, holder
                                IO->>-D: reserved, mine
                                D->>L: TAPE RESERVE COMPLETED (INFO) or REFUSED (WARNING)
                            end
                            D->>+IO: ask status()
                            IO->>+K: MTIOCGET
                            K->>-IO: gstat, dsreg
                            IO-->>D: None after 2 s, the known tape stays
                            IO->>-D: no tape, online, write protect, density
                            opt not online and a cartridge is in
                                D->>+IO: ask ready()
                                IO->>+K: TEST UNIT READY
                                K->>-IO: sense
                                IO->>-D: no medium, unloaded, or loading
                            end
                        end
                        opt the tape differs (state, type, write protect)
                            D->>TP: Tape.of(status, sense)
                            D->>L: TAPE CHANGE (INFO)
                            opt ONLINE or WRITE_PROTECT
                                D->>CM: read()
                                CM->>J: Add(READ_ATTRIBUTES), queued
                            end
                        end
                        D-->>H: an exception
                        H-->>L: TAPE ASK FAILED (ERROR), once per drive
                    deactivate D
                    H->>H: _lookAt(drive): is there a look of this tape object in looks?
                    opt no look of this tape yet, not released, no orders, its job does not run, ONLINE or WRITE_PROTECT
                        H->>R: ReadJob(drive, tocDir), look()
                        activate R
                            R->>D: requireTape()
                            activate D
                                rect rgba(130,100,160,0.3)
                                    D->>+IO: ask status(), maybe ready()
                                    IO->>+K: MTIOCGET, TEST UNIT READY
                                    K->>-IO: gstat, dsreg, sense
                                    IO->>-D: the tape
                                end
                                D->>TP: Tape.of(status, sense), always anew
                                D->>CM: read(), queued again: the chip is read before the TOC
                                D-->>R: ValueError: not usable after all, the next beat asks again
                            deactivate D
                            R->>+J: NewList(host/drive id): a list of the drive, the drives look side by side
                            J-->>R: JobBusy: a look of the drive runs, the next beat asks again
                            J->>-R: runlist
                            R->>J: Add() rewind, read of the first TOC, rewind (always), CHECK (prepare _firstToc): tape = drive id
                        deactivate R
                        H->>H: looks[drive id] = the job: OPEN or FAILED later, as for toc (phases 4 and 5); once per tape
                    end
                    H->>D: _asdict()
                    activate D
                        D->>D: state: refresh(), tape: refresh()
                        D->>+CM: _asdict()
                        CM->>J: Get(entry), per field while a chip step is pending
                        CM->>-D: app_name, version, fingerprint, error
                        D->>H: the drive as a dict
                    deactivate D
                    H->>R: the look of this tape object, if there is one
                    R->>H: toc: state, fingerprint, header, messages; null without a look of this tape
                end
            end
        end
        rect rgba(128,128,128,0.12)
            Note over H,OS: 4. The host, without the lock
            H->>+OS: hostname, address (UDP connect, sends nothing), boot time
            OS->>-H: the values
            H->>+OS: cpu_percent (waits 100 ms), memory, load
            OS->>-H: the values
            H->>+J: Run(Command(findmnt -D -J -b), 2000 ms)
            J->>+OS: findmnt
            OS->>-J: JSON
            J-->>H: findmnt failed or took longer than 2 s: no mounts
            J->>-H: mounts, without tmpfs, devtmpfs, efivarfs
            H->>+J: Summary(), Errors()
            J->>-H: jobs per caller, the number of errors
            H->>H: snapshot = all of it, replaced as a whole
        end
        H-->>L: an exception in a beat: REST HEARTBEAT FAILED (ERROR) with traceback, the next beat tries again
    end
    deactivate H
```

## `GET /`

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Execution
        participant L as Log
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The greeting
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: GET /
            activate T
                T->>H: greeter()
                activate H
                    H->>T: 200 THIS IS A TBKD BACKEND! (kept)
                deactivate H
                T->>L: REST GET / 200 elapsed_ms (DEBUG)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
```

## `GET /host`

A reachability probe for the client. It has nothing to do with the heartbeat thread.

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Execution
        participant L as Log
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The host is reachable
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: GET /host
            activate T
                T->>H: heartbeat()
                activate H
                    H->>T: 200, empty
                deactivate H
                T->>L: REST GET /host 200 elapsed_ms (DEBUG)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
```

## `POST /host/threadlimit/{count}`

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Execution
        participant J as Job
        participant L as Log
    end
    rect rgba(128,128,128,0.12)
        Note over C,J: 1. Set the thread limit
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: POST /host/threadlimit/{count}
            activate T
                T->>H: setThreadlimit(count)
                activate H
                    H-->>T: 400 ThreadLimit out of range: below 1 or above the threads of the host (kept)
                    H->>L: REST CHANGE thread limit, from, to (INFO)
                    H->>J: limit = count, without the lock
                    H->>T: 200 ThreadLimit set (kept)
                deactivate H
                T->>L: REST POST status elapsed_ms (INFO)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
```

## `GET /host/debug`

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Execution
        participant L as Log
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The entry point for debugging
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: GET /host/debug
            activate T
                T->>H: debug()
                activate H
                    H-->>T: 400, empty: Host.DEBUG is set (kept)
                    H->>T: 418 No Bugs found (kept)
                deactivate H
                T->>L: REST GET status elapsed_ms (DEBUG)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
```

## `GET /host/status`

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Execution
        participant J as Job
        participant L as Log
    end
    rect rgba(128,128,128,0.12)
        Note over C,J: 1. The snapshot of the last beat
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: GET /host/status
            activate T
                T->>H: status()
                activate H
                    H->>H: _asdict(): _seen()
                    opt no snapshot yet
                        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
                    end
                    H->>+J: limit, without the lock
                    J->>-H: the thread limit
                    H->>H: the snapshot without messages, thread_limit, last_response
                    H->>T: 200 JSON
                deactivate H
                T->>L: REST GET /host/status 200 elapsed_ms (DEBUG)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
```

## `GET /host/drives`

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Execution
        participant L as Log
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The drives of the last beat
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: GET /host/drives
            activate T
                T->>H: drives()
                activate H
                    H->>H: _seen()
                    opt no snapshot yet
                        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
                    end
                    H-->>T: 204: no drives and no ERROR message (kept)
                    H->>T: 200 timestamp, tape_drives (null where a drive is gone), messages (kept)
                deactivate H
                T->>L: REST GET /host/drives status elapsed_ms (DEBUG)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
```

## `GET /host/drives/{drive}`

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Objects
        participant D as TapeDrive
        participant R as ReadJob
        participant TP as Tape
        participant CM as CartridgeMemory
    end
    box transparent Execution
        participant J as Job
        participant IO as TD_Ioctl
        participant L as Log
    end
    box transparent Kernel
        participant K as st driver and drive
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The request, find the drive
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: GET /host/drives/{drive}
            activate T
                T->>H: drive(drive)
                activate H
                    H->>H: _drive(drive): _seen()
                    opt no snapshot yet
                        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
                    end
                    H-->>T: 404 No such drive: unknown index, or the drive is gone (kept)
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,K: 2. Describe the drive as it is now
        rect rgba(250,150,50,0.25)
                    H->>D: _asdict()
                    activate D
                        D->>D: state: refresh(), take over its finished steps, from the entries it keeps
                        opt a step finished since the last look
                            D->>TP: rewound(), loaded(), moved() or a new Tape
                        end
                        D->>+J: Orders(drive id)
                        J->>-D: what waits or runs for the drive, whoever queued it (a chip read too): the state
                        opt a load has finished and the drive is idle
                            D->>D: refreshTape()
                            D->>+J: Occupied(drive id)
                            J->>-D: false
                            rect rgba(130,100,160,0.3)
                                D->>+IO: ask status()
                                IO->>+K: MTIOCGET
                                K->>-IO: gstat, dsreg
                                IO->>-D: no tape, online, write protect, begin of tape, density
                                opt not online and a cartridge is in
                                    D->>+IO: ask ready()
                                    IO->>+K: TEST UNIT READY
                                    K->>-IO: sense
                                    IO->>-D: no medium, unloaded, or loading
                                end
                            end
                            D->>TP: Tape.of(status, sense), loaded()
                            opt ONLINE or WRITE_PROTECT
                                D->>CM: read()
                                CM->>J: Add(READ_ATTRIBUTES, tape = drive id), queued: the state says so from now on
                            end
                        end
                        D->>D: tape: refresh() again
                        D->>+TP: _asdict()
                        TP->>+CM: _asdict()
                        CM->>J: Get(entry), once per field while a chip step is pending
                        CM->>-TP: app_name, version, fingerprint, error
                        TP->>-D: state, type, write_protect, begin_of_tape, override, blocksize, cartridge_memory
                        D-->>H: an exception: the drive stays in the answer with its path and the error
                        D->>H: environment, drive_info, state, error, blocksize, reservation, tape, command
                    deactivate D
                    H->>R: the look of this tape object (looks), if there is one
                    R->>H: toc: state, fingerprint, header, messages; null without a look of this tape
        end
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 3. The answer
        rect rgba(80,170,80,0.25)
                    H->>T: 200 timestamp, tape_drive
                deactivate H
                T->>L: REST GET status elapsed_ms (DEBUG)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
```

## `POST /host/drives/{drive}/rewind`

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Objects
        participant D as TapeDrive
        participant TP as Tape
        participant CM as CartridgeMemory
    end
    box transparent Execution
        participant J as Job
        participant S as JobScheduler
        participant IO as TD_Ioctl
        participant L as Log
    end
    box transparent Kernel
        participant K as st driver and drive
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The request, find the drive
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: POST /host/drives/{drive}/rewind
            activate T
                T->>H: rewind(drive)
                activate H
                    H->>H: _drive(drive): _seen()
                    opt no snapshot yet
                        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
                    end
                    H-->>T: 404 No such drive: unknown index, or the drive is gone (kept)
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,K: 2. Ask the idle drive what is in it (_tapeNow)
        rect rgba(250,150,50,0.25)
                    H-->>H: _orders(): the drive is released, reserve takes it back; it is not asked
                    H->>+J: Occupied(drive id)
                    J-->>H: true: the drive has orders, it is not asked
                    J->>-H: false
                    H->>D: refresh()
                    activate D
                        D->>D: take over its finished steps, from the entries it keeps
                        D->>+J: Orders(drive id)
                        J->>-D: none, as Occupied() said
                    deactivate D
                    H->>D: refreshTape(reread=False)
                    activate D
                        D->>+J: Occupied(drive id)
                        J->>-D: false
                        rect rgba(130,100,160,0.3)
                            D->>+IO: ask status()
                            IO->>+K: MTIOCGET
                            K->>-IO: gstat, dsreg
                            IO-->>D: None after 2 s: the known tape stays
                            IO->>-D: no tape, online, write protect, density
                            opt not online and a cartridge is in
                                D->>+IO: ask ready()
                                IO->>+K: TEST UNIT READY
                                K->>-IO: sense
                                IO->>-D: no medium, unloaded, or loading
                            end
                        end
                        opt the tape differs (state, type, write protect)
                            D->>TP: Tape.of(status, sense)
                            D->>L: TAPE CHANGE (INFO)
                            opt ONLINE or WRITE_PROTECT
                                D->>CM: read()
                                CM->>J: Add(READ_ATTRIBUTES), queued before the rewind
                            end
                        end
                    deactivate D
                    H->>D: tape.state
                    activate D
                        D->>D: refresh() again
                        D-->>H: NO_TAPE, UNLOADED or NOT_READY: a refusal
                        D->>H: ONLINE, WRITE_PROTECT or UNKNOWN
                    deactivate D
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,L: 3. Queue the rewind, still under Job.lock
        rect rgba(250,150,50,0.25)
                    H->>D: Rewind()
                    activate D
                        D->>+J: Add(CallCommand(TD_Ioctl.rewind), tape = drive id, deadline 600 s)
                        J->>-D: entry id
                        D->>D: entries += REWIND
                        D->>L: TAPE REWIND QUEUED (INFO)
                    deactivate D
        end
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 4. The answer, the rewind is not waited for
        rect rgba(80,170,80,0.25)
                    H-->>T: 409 Rewind refused: the drive is released, the drive has orders, no tape, not loaded, not ready (kept)
                    H->>T: 202 Rewind queued (kept)
                deactivate H
                T->>L: REST POST status elapsed_ms (INFO)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
    rect rgba(128,128,128,0.12)
        Note over S,K: 5. Later: the scheduler runs the rewind
        rect rgba(10,140,210,0.22)
            activate S
            S->>J: Refresh() every 500 ms under Job.lock: _startEntries()
            activate J
                J->>IO: rewind(nst) in a CallCommand thread, the oldest entry of the drive first
                activate IO
                J->>L: JOB REWIND START (INFO)
            deactivate J
            deactivate S
                rect rgba(130,100,160,0.3)
                    IO->>K: open O_NONBLOCK, MTIOCTOP MTREW, MTSETBLK 0, close
                    activate K
                        Note over IO,K: up to about 90 s, cannot be interrupted
                        K-->>IO: ENOMEDIUM, EBUSY or EIO
                        IO-->>K: on EIO: TEST UNIT READY, MTIOCGET, why it is not ready
                        K->>IO: done
                    deactivate K
                end
                IO-->>J: exit code NO_MEDIUM, BUSY, NOT_READY, UNLOADED or 1
                IO->>J: exit code 0
            deactivate IO
            activate S
            S->>J: Refresh(): _updateStates()
            activate J
                J-->>L: JOB REWIND END FAILED (ERROR), or KILLED after 600 s (WARNING)
                J->>L: JOB REWIND END COMPLETED (INFO)
            deactivate J
            deactivate S
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,L: 6. Later: whoever looks first takes it over (GET drive, the heartbeat, the next step), once
        rect rgba(10,140,210,0.22)
            H->>D: refresh()
            activate D
                D->>D: the entry of the step, kept: the registry may have forgotten it
                D-->>D: FAILED or KILLED
                D-->>D: state NO_TAPE, BUSY, NOT_READY, UNLOADED or ERROR, error says why, a new Tape on NO_TAPE
                D-->>L: TAPE REWIND FAILED (ERROR)
                D->>D: COMPLETED
                D->>TP: rewound(): at its begin, ONLINE
                D->>L: TAPE REWIND COMPLETED (DEBUG)
            deactivate D
        end
    end
```

## `POST /host/drives/{drive}/eject`

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Objects
        participant D as TapeDrive
        participant TP as Tape
        participant CM as CartridgeMemory
    end
    box transparent Execution
        participant J as Job
        participant S as JobScheduler
        participant IO as TD_Ioctl
        participant L as Log
    end
    box transparent Kernel
        participant K as st driver and drive
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The request, find the drive
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: POST /host/drives/{drive}/eject
            activate T
                T->>H: eject(drive)
                activate H
                    H->>H: _drive(drive): _seen()
                    opt no snapshot yet
                        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
                    end
                    H-->>T: 404 No such drive: unknown index, or the drive is gone (kept)
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,K: 2. Ask the idle drive what is in it (_tapeNow)
        rect rgba(250,150,50,0.25)
                    H-->>H: _orders(): the drive is released, reserve takes it back; it is not asked
                    H->>+J: Occupied(drive id)
                    J-->>H: true: the drive has orders, it is not asked
                    J->>-H: false
                    H->>D: refresh()
                    activate D
                        D->>D: take over its finished steps, from the entries it keeps
                        D->>+J: Orders(drive id)
                        J->>-D: none, as Occupied() said
                    deactivate D
                    H->>D: refreshTape(reread=False)
                    activate D
                        D->>+J: Occupied(drive id)
                        J->>-D: false
                        rect rgba(130,100,160,0.3)
                            D->>+IO: ask status()
                            IO->>+K: MTIOCGET
                            K->>-IO: gstat, dsreg
                            IO-->>D: None after 2 s: the known tape stays
                            IO->>-D: no tape, online, write protect, density
                            opt not online and a cartridge is in
                                D->>+IO: ask ready()
                                IO->>+K: TEST UNIT READY
                                K->>-IO: sense
                                IO->>-D: no medium, unloaded, or loading
                            end
                        end
                        opt the tape differs (state, type, write protect)
                            D->>TP: Tape.of(status, sense)
                            D->>L: TAPE CHANGE (INFO)
                            opt ONLINE or WRITE_PROTECT
                                D->>CM: read()
                                CM->>J: Add(READ_ATTRIBUTES), queued before the eject
                            end
                        end
                    deactivate D
                    H->>D: tape.state
                    activate D
                        D->>D: refresh() again
                        D-->>H: NO_TAPE, UNLOADED (out already) or NOT_READY: a refusal
                        D->>H: ONLINE, WRITE_PROTECT or UNKNOWN
                    deactivate D
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,L: 3. Queue the eject, still under Job.lock
        rect rgba(250,150,50,0.25)
                    H->>D: Eject()
                    activate D
                        D->>+J: Add(CallCommand(TD_Ioctl.eject), tape = drive id, deadline 600 s)
                        J->>-D: entry id
                        D->>D: entries += EJECT
                        D->>L: TAPE EJECT QUEUED (INFO)
                    deactivate D
        end
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 4. The answer, the eject is not waited for
        rect rgba(80,170,80,0.25)
                    H-->>T: 409 Eject refused: the drive is released, the drive has orders, no tape, unloaded already, not ready (kept)
                    H->>T: 202 Eject queued (kept)
                deactivate H
                T->>L: REST POST status elapsed_ms (INFO)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
    rect rgba(128,128,128,0.12)
        Note over S,K: 5. Later: the scheduler runs the eject
        rect rgba(10,140,210,0.22)
            activate S
            S->>J: Refresh() every 500 ms under Job.lock: _startEntries()
            activate J
                J->>IO: eject(nst) in a CallCommand thread, the oldest entry of the drive first
                activate IO
                J->>L: JOB EJECT START (INFO)
            deactivate J
            deactivate S
                rect rgba(130,100,160,0.3)
                    IO->>K: open O_NONBLOCK, MTIOCTOP MTOFFL (rewind and unload), close
                    activate K
                        Note over IO,K: up to about 20 s, cannot be interrupted
                        K-->>IO: ENOMEDIUM, EBUSY or another error
                        K->>IO: done
                    deactivate K
                end
                IO-->>J: exit code NO_MEDIUM, BUSY or 1
                IO->>J: exit code 0
            deactivate IO
            activate S
            S->>J: Refresh(): _updateStates()
            activate J
                J-->>L: JOB EJECT END FAILED (ERROR), or KILLED after 600 s (WARNING)
                J->>L: JOB EJECT END COMPLETED (INFO)
            deactivate J
            deactivate S
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,L: 6. Later: whoever looks first takes it over (GET drive, the heartbeat, the next step), once
        rect rgba(10,140,210,0.22)
            H->>D: refresh()
            activate D
                D->>D: the entry of the step, kept: the registry may have forgotten it
                D-->>D: FAILED or KILLED
                D-->>D: state NO_TAPE, BUSY or ERROR, error says why, a new Tape on NO_TAPE
                D-->>L: TAPE EJECT FAILED (ERROR)
                D->>D: COMPLETED
                D->>L: TAPE EJECT COMPLETED (INFO)
                D->>TP: a new Tape: UNLOADED, the cartridge stays in the drive
                Note over H,TP: the next ask of the heartbeat finds NO_TAPE once it is taken out
            deactivate D
        end
    end
```

## `POST /host/drives/{drive}/load`

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Objects
        participant D as TapeDrive
        participant TP as Tape
        participant CM as CartridgeMemory
    end
    box transparent Execution
        participant J as Job
        participant S as JobScheduler
        participant IO as TD_Ioctl
        participant L as Log
    end
    box transparent Kernel
        participant K as st driver and drive
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The request, find the drive
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: POST /host/drives/{drive}/load
            activate T
                T->>H: load(drive)
                activate H
                    H->>H: _drive(drive): _seen()
                    opt no snapshot yet
                        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
                    end
                    H-->>T: 404 No such drive: unknown index, or the drive is gone (kept)
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,K: 2. Ask the idle drive what is in it (_tapeNow)
        rect rgba(250,150,50,0.25)
                    H-->>H: _orders(): the drive is released, reserve takes it back; it is not asked
                    H->>+J: Occupied(drive id)
                    J-->>H: true: the drive has orders, it is not asked
                    J->>-H: false
                    H->>D: refresh()
                    activate D
                        D->>D: take over its finished steps, from the entries it keeps
                        D->>+J: Orders(drive id)
                        J->>-D: none, as Occupied() said
                    deactivate D
                    H->>D: refreshTape(reread=False)
                    activate D
                        D->>+J: Occupied(drive id)
                        J->>-D: false
                        rect rgba(130,100,160,0.3)
                            D->>+IO: ask status()
                            IO->>+K: MTIOCGET
                            K->>-IO: gstat, dsreg
                            IO-->>D: None after 2 s: the known tape stays
                            IO->>-D: no tape, online, write protect, density
                            opt not online and a cartridge is in
                                D->>+IO: ask ready()
                                IO->>+K: TEST UNIT READY
                                K->>-IO: sense
                                IO->>-D: no medium, unloaded, or loading
                            end
                        end
                        opt the tape differs (state, type, write protect)
                            D->>TP: Tape.of(status, sense)
                            D->>L: TAPE CHANGE (INFO)
                            opt ONLINE or WRITE_PROTECT
                                D->>CM: read()
                                CM->>J: Add(READ_ATTRIBUTES), queued
                            end
                        end
                    deactivate D
                    H->>D: tape.state
                    activate D
                        D->>D: refresh() again
                        D-->>H: ONLINE, WRITE_PROTECT, NO_TAPE or NOT_READY: a refusal
                        D->>H: UNLOADED or UNKNOWN
                    deactivate D
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,L: 3. Queue the load, still under Job.lock
        rect rgba(250,150,50,0.25)
                    H->>D: Load()
                    activate D
                        D->>+J: Add(CallCommand(TD_Ioctl.load), tape = drive id, deadline 300 s)
                        J->>-D: entry id
                        D->>D: entries += LOAD
                        D->>L: TAPE LOAD QUEUED (INFO)
                    deactivate D
        end
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 4. The answer, the load is not waited for
        rect rgba(80,170,80,0.25)
                    H-->>T: 409 Load refused: the drive is released, the drive has orders, a tape is loaded, no cartridge, not ready (kept)
                    H->>T: 202 Load queued (kept)
                deactivate H
                T->>L: REST POST status elapsed_ms (INFO)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
    rect rgba(128,128,128,0.12)
        Note over S,K: 5. Later: the scheduler runs the load
        rect rgba(10,140,210,0.22)
            activate S
            S->>J: Refresh() every 500 ms under Job.lock: _startEntries()
            activate J
                J->>IO: load(nst) in a CallCommand thread, the oldest entry of the drive first
                activate IO
                J->>L: JOB LOAD START (INFO)
            deactivate J
            deactivate S
                rect rgba(130,100,160,0.3)
                    IO->>K: open O_NONBLOCK, MTIOCTOP MTLOAD, close
                    activate K
                        Note over IO,K: up to about 15 s, cannot be interrupted
                        K-->>IO: ENOMEDIUM, EBUSY or another error
                        K->>IO: done
                    deactivate K
                end
                IO-->>J: exit code NO_MEDIUM, BUSY or 1
                IO->>J: exit code 0
            deactivate IO
            activate S
            S->>J: Refresh(): _updateStates()
            activate J
                J-->>L: JOB LOAD END FAILED (ERROR), or KILLED after 300 s (WARNING)
                J->>L: JOB LOAD END COMPLETED (INFO)
            deactivate J
            deactivate S
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,K: 6. Later: whoever looks first takes it over (GET drive, the heartbeat, the next step), once
        rect rgba(10,140,210,0.22)
            H->>D: refresh()
            activate D
                D->>D: the entry of the step, kept: the registry may have forgotten it
                D-->>D: FAILED or KILLED
                D-->>D: state NO_TAPE, BUSY or ERROR, error says why, a new Tape on NO_TAPE
                D-->>L: TAPE LOAD FAILED (ERROR)
                D->>D: COMPLETED
                D->>L: TAPE LOAD COMPLETED (INFO)
                D->>TP: loaded(): ONLINE, not known to be at its begin
                D->>D: _gather: ask the tape once the drive is idle
                opt the drive is idle
                    D->>D: refreshTape()
                    rect rgba(130,100,160,0.3)
                        D->>+IO: ask status(), maybe ready()
                        IO->>+K: MTIOCGET, TEST UNIT READY
                        K->>-IO: gstat, dsreg, sense
                        IO->>-D: the tape
                    end
                    D->>TP: Tape.of(status, sense), loaded()
                    opt ONLINE or WRITE_PROTECT
                        D->>CM: read()
                        CM->>J: Add(READ_ATTRIBUTES), queued
                    end
                end
            deactivate D
        end
    end
```

## `POST /host/drives/{drive}/release`, `reserve`

One method, `reservation(drive, reserve)`.

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Objects
        participant D as TapeDrive
    end
    box transparent Execution
        participant J as Job
        participant IO as TD_Ioctl
        participant L as Log
    end
    box transparent Kernel
        participant K as st driver and drive
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The request, find the drive
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: POST /host/drives/{drive}/release or reserve
            activate T
                T->>H: reservation(drive, reserve)
                activate H
                    H->>H: _drive(drive): _seen()
                    opt no snapshot yet
                        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
                    end
                    H-->>T: 404 No such drive: unknown index, or the drive is gone (kept)
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,K: 2. Release or reserve, the scheduler starts no dd meanwhile
        rect rgba(250,150,50,0.25)
                    H->>+J: Occupied(drive id)
                    J-->>H: true: the drive has orders, it is not asked
                    J->>-H: false
                    H->>D: reserve(): released = false, or release(): released = true, also if it fails
                    activate D
                        rect rgba(130,100,160,0.3)
                            D->>+IO: ask reserve() or release()
                            IO->>+K: reserve: PR OUT REGISTER AND IGNORE (key of the host), PR OUT RESERVE exclusive<br>release: PR OUT RELEASE, PR OUT REGISTER AND IGNORE (key 0)
                            K-->>IO: RESERVATION CONFLICT: somebody else holds it
                            K->>-IO: GOOD
                            IO-->>D: RESERVED, or no answer within 2 s: error
                            IO->>-D: done
                            D->>+IO: ask reservation()
                            IO->>+K: PR IN READ KEYS, READ RESERVATION
                            K->>-IO: keys, holder
                            IO->>-D: keys, holder, mine
                        end
                        D-->>L: TAPE RESERVE or RELEASE REFUSED (WARNING)
                        D->>L: TAPE RESERVE or RELEASE COMPLETED (INFO)
                        D-->>H: not done: refusal = drive.error
                        D->>H: done
                    deactivate D
        end
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 3. The answer
        rect rgba(80,170,80,0.25)
                    H-->>T: 409 Reserve or Release refused: the drive has orders, or the reason (kept)
                    H->>T: 200 Drive reserved or released (kept)
                deactivate H
                T->>L: REST POST status elapsed_ms (INFO)
                T->>C: the answer
            deactivate T
            deactivate C
            Note over C,K: a released drive is not asked by the heartbeat and takes nothing but reserve: dd by hand works
        end
    end
```

## `POST /host/drives/{drive}/toc`

The heartbeat makes the same look for every new tape ([the heartbeat](#the-heartbeat), phase 3); `toc` reads the
TOC again on request.

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Objects
        participant R as ReadJob
        participant D as TapeDrive
        participant TOC as TableOfContent
    end
    box transparent Execution
        participant J as Job
        participant S as JobScheduler
        participant IO as TD_Ioctl
        participant L as Log
    end
    box transparent Kernel
        participant K as st driver and drive
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The request, find the drive
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: POST /host/drives/{drive}/toc
            activate T
                T->>H: toc(drive)
                activate H
                    H->>H: _drive(drive): _seen()
                    opt no snapshot yet
                        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
                    end
                    H-->>T: 404 No such drive: unknown index, or the drive is gone (kept)
                    H->>R: ReadJob(drive, tocDir)
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,K: 2. The rule, and the look queued, under the lock
        rect rgba(250,150,50,0.25)
                    H-->>H: _orders(): the drive is released, reserve takes it back; it is not asked
                    H->>+J: Occupied(drive id)
                    J-->>H: true: the drive has orders, it is not asked
                    J->>-H: false
                    H->>R: state of the last job of the drive (requests)
                    R-->>H: RUNNING: its job is still running
                    H->>R: look()
                    activate R
                        R->>D: requireTape()
                        activate D
                            D->>D: refresh(), as for one drive
                            rect rgba(130,100,160,0.3)
                                D->>+IO: ask status(), maybe ready()
                                IO->>+K: MTIOCGET, TEST UNIT READY
                                K->>-IO: gstat, dsreg, sense
                                IO->>-D: the tape
                            end
                            D->>D: Tape.of(status, sense), always anew; ONLINE or WRITE_PROTECT: chip read queued
                            D-->>L: TAPE JOB REFUSED (WARNING)
                            D-->>R: ValueError: no tape, not loaded, not ready
                        deactivate D
                        R->>+J: NewList(host/drive id): a list of the drive, the fingerprint is not known yet
                        J-->>R: JobBusy: another look of the drive runs
                        J->>-R: runlist
                        R->>D: Rewind(), Read(count 4096, first TOC), Rewind(always)
                        activate D
                            D->>J: Add() each, tape = drive id; the drive keeps the entries
                            D->>L: TAPE REWIND QUEUED (INFO), twice
                        deactivate D
                        R->>J: Add(true, waits for read and rewind, always, prepare _firstToc): CHECK
                        R->>R: keeps the four entries
                    deactivate R
                    H->>H: requests[drive id] = (toc, the job), looks[drive id] = the job
        end
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 3. The answer, the look is not waited for
        rect rgba(80,170,80,0.25)
                    H-->>T: 409 TOC refused: the drive is released, the drive has orders, its job is still running, another look of the drive runs, no tape, not loaded, not ready (kept)
                    H->>T: 202 TOC queued (kept)
                deactivate H
                T->>L: REST POST status elapsed_ms (INFO)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
    rect rgba(128,128,128,0.12)
        Note over S,K: 4. Later: the scheduler runs the steps of the drive in order, as a rewind (phase 5)
        rect rgba(10,140,210,0.22)
            activate S
            S->>J: Refresh() every 500 ms under Job.lock
            activate J
                rect rgba(130,100,160,0.3)
                    J->>IO: rewind(nst), in a CallCommand thread
                    IO->>K: MTREW
                    J->>K: dd if=nst status=none bs=64K count=4096: the leading TOC as the output
                    K-->>J: an error, nothing to read: the runlist is aborted, the closing rewind runs
                    J->>IO: rewind(nst), always
                    IO->>K: MTREW
                end
                J->>L: JOB REWIND, READ, REWIND START and END (INFO)
            deactivate J
            deactivate S
        end
    end
    rect rgba(128,128,128,0.12)
        Note over S,L: 5. Later: the check, once read and rewind have ended, however they ended
        rect rgba(10,140,210,0.22)
            activate S
            S->>J: Refresh(): _startEntries(), the CHECK
            activate J
                J->>R: prepare: _firstToc()
                activate R
                    R->>J: Failed(runlist), the output of the read
                    R->>TOC: readHeader(text)
                    TOC-->>R: not a tbkd TOC
                    R-->>R: FAILED: Cannot read the first TOC, and why (the step that failed, blocks larger than 64K, or no TOC)
                    TOC->>R: header
                    R-->>R: FAILED: The first TOC has no fingerprint
                    R->>D: tape.cartridgeMemory: the fingerprint of the chip
                    R-->>L: TAPE COMPARE DIFFERENT (WARNING): another one in the chip, a message
                    R->>TOC: stopped(library, header): what the TOC library of this host knows of the write
                    TOC-->>R: its leading TOC without a trailing one, or a FAILED trailing one: a message, the tape is not valid
                    R->>R: OPEN, header
                deactivate R
                J->>L: JOB CHECK START, END (INFO)
            deactivate J
            deactivate S
        end
    end
```

## `GET /host/drives/{drive}/job`

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Objects
        participant R as the job: ReadJob, WriteJob, FormatJob, BlockSizeBenchmark
    end
    box transparent Execution
        participant L as Log
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The request, find the drive and its last request
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: GET /host/drives/{drive}/job
            activate T
                T->>H: job(drive)
                activate H
                    H->>H: _drive(drive): _seen()
                    opt no snapshot yet
                        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
                    end
                    H-->>T: 404 No such drive: unknown index, or the drive is gone (kept)
                    H-->>T: 204: no request of the drive since tbkd started
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,R: 2. What the job kept, under Job.lock: its steps ask their commands, as the scheduler does
                    H->>R: _asdict()
                    activate R
                        R->>R: state from the entries it keeps: the registry may have forgotten them
                        R->>R: files, of a restore or a write: each File keeps its entries as well
                        R->>R: of a benchmark: the rate per block size and the pick, from the progress of dd; each row names its write (id)
                        R->>R: steps: every entry it keeps, as in /host/jobs, the look's or the restore's, of a format also the write of the chip
                        R-->>R: what a step waits for: its depends_on and wait_for are ids in the same steps, with state and command.progress, elapsed_ms, io
                        R->>H: runlist, state, drive; of a look or restore target, validate, header, messages, files; of a write source, encryption, checksum, fingerprint, messages, files; of a format fingerprint, header, messages; of a benchmark ideal_mib_s, bytes_per_candidate, results, blocksize, note, messages; last steps
                    deactivate R
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 3. The answer
        rect rgba(80,170,80,0.25)
                    H->>T: 200 timestamp, request, job
                deactivate H
                T->>L: REST GET status elapsed_ms (DEBUG)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
```

## `POST /host/drives/{drive}/write`

The write continues the look of the drive, the heartbeat's ([the heartbeat](#the-heartbeat), phase 3) or
[toc](#post-hostdrivesdrivetoc)'s: it takes the fingerprint that look found and reads nothing first. The source is scanned during the request, without the lock, so what it refuses comes back at once.

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Objects
        participant W as WriteJob
        participant F as Folder and File
        participant R as ReadJob
        participant D as TapeDrive
        participant TOC as TableOfContent
    end
    box transparent Execution
        participant J as Job
        participant S as JobScheduler
        participant IO as TD_Ioctl
        participant L as Log
    end
    box transparent Kernel
        participant K as st driver and drive
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The request, find the drive, the body
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: POST /host/drives/{drive}/write {source, passphrase, encryption, checksum, eject}
            activate T
                T->>H: write(drive, the JSON or None)
                activate H
                    H->>H: _drive(drive): _seen()
                    opt no snapshot yet
                        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
                    end
                    H-->>T: 404 No such drive: unknown index, or the drive is gone (kept)
                    H->>H: _wrongBody(): an object of its fields only, a source, each field of its type, encryption and checksum one of their names
                    H->>H: unencrypted unless a passphrase is given, then AES256CBC unless named; SHA256 unless named
                    H-->>T: 400 Write refused: the body is no JSON object, unknown field ..., no source, encryption must be one of ..., encryption AES256CBC needs a passphrase, encryption NONE takes no passphrase (kept)
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,J: 2. The look it continues, under the lock
        rect rgba(250,150,50,0.25)
                    H-->>H: _orders(): the drive is released, reserve takes it back; it is not asked
                    H->>+J: Occupied(drive id)
                    J-->>H: true: the drive has orders
                    J->>-H: false
                    H->>H: _running(): the job of the last request of the drive is still running
                    H->>R: the look of the drive (looks): its tape, its state
                    R-->>H: none, or of another tape object: the leading TOC of this tape is not read yet
                    R-->>H: FAILED: its reason, change the tape or format it
                    R->>H: OPEN, the fingerprint (of the chip if it has one, else of the leading TOC)
        end
                    H-->>T: 409 Write refused: the reason (kept)
    end
    rect rgba(128,128,128,0.12)
        Note over H,J: 3. The source scanned, without the lock: the drives go on
                    H->>W: WriteJob(source, drive, passphrase, tocDir, checksum, encryption, eject, unencrypted for NONE)
                    activate W
                        W->>F: Folder(source)
                        activate F
                            F->>J: Run(find source ! -type f ! -type d), then (find source -type f): urgent
                            F-->>W: SystemError: not only regular files, the scan failed
                            F->>J: Run(stat) per file: its size; a new key per file
                            F->>F: largest first, then by path: the order on the tape
                        deactivate F
                        W->>TOC: TableOfContent(folder, header of the drive)
                    deactivate W
                    H-->>T: 400 Write refused: the reason (kept)
    end
    rect rgba(128,128,128,0.12)
        Note over H,K: 4. Asked again and queued, under the lock: nothing comes between the check and the job
        rect rgba(250,150,50,0.25)
                    H->>H: _looked(drive) again: the scan took its time
                    H->>W: queue(fingerprint and header of the look)
                    activate W
                        W->>W: _check(): files, they fit the tape
                        W->>D: requireTape()
                        activate D
                            rect rgba(130,100,160,0.3)
                                D->>+IO: ask status(), maybe ready()
                                IO->>+K: MTIOCGET, TEST UNIT READY
                                K->>-IO: gstat, dsreg, sense
                                IO->>-D: the tape
                            end
                            D->>D: Tape.of(status, sense), always anew; ONLINE or WRITE_PROTECT: chip read queued
                            D-->>W: ValueError: no tape, not loaded, not ready
                        deactivate D
                        W-->>H: ValueError: no files, write protected, the files do not fit
                        W->>+J: NewList(fingerprint): the job of the tape
                        J-->>W: JobBusy: a job of the tape runs
                        J->>-W: runlist
                        W->>D: Rewind(), Read(first TOC), Rewind(): the tape may have been swapped since the look
                        W->>J: Add(true, after the second rewind, prepare _sameTape): CHECK
                        W->>D: Write(first TOC, after the CHECK, prepare _firstToc)
                        W->>F: queueWrite(): per file Validate() (the checksum), then Write(drive, after it)
                        F->>D: Write(file, through its encryption)
                        W->>D: Write(last TOC, always, prepare _lastToc), Rewind(always), Eject() if asked
                        activate D
                            D->>J: Add() each, tape = drive id; the drive keeps the entries
                            D->>L: TAPE REWIND QUEUED (INFO)
                        deactivate D
                        W->>W: keeps its entries, the files keep theirs
                    deactivate W
                    H->>H: requests[drive id] = (write, the job); the look is dropped: the write replaces the TOC
        end
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 5. The answer, the write is not waited for
        rect rgba(80,170,80,0.25)
                    H-->>T: 409 Write refused: no tape, write protected, no files, they do not fit, a job of the tape runs (kept)
                    H->>T: 202 Write queued (kept)
                deactivate H
                T->>L: REST POST status elapsed_ms (INFO)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
    rect rgba(128,128,128,0.12)
        Note over W,K: 6. Later: the scheduler runs the steps of the drive in order, the checksums beside them
        rect rgba(10,140,210,0.22)
            activate S
            S->>J: Refresh() every 500 ms under Job.lock
            activate J
                J->>F: openssl sha256 per file, up to the thread limit: no drive
                rect rgba(130,100,160,0.3)
                    J->>IO: rewind(nst), in a CallCommand thread
                    IO->>K: MTREW
                    J->>K: dd if=nst bs=64K: the leading TOC, read again
                    J->>IO: rewind(nst)
                    IO->>K: MTREW
                    J->>W: prepare: _sameTape(), the CHECK: the leading TOC is the one the look read
                    W-->>J: another one, a tape swapped since: JobStop, REFUSED with a message (WARNING), nothing is written, the closing rewind runs, recheck(): the heartbeat looks at the new tape
                    J->>W: prepare: _firstToc(), the plan and the keys sealed, fed to dd
                    J->>K: dd of=nst bs=64K: the leading TOC
                    J->>K: openssl enc < file | dd of=nst: per file, after its checksum
                    J->>W: prepare: _lastToc(), COMPLETE or FAILED, the checksums
                    J->>K: dd of=nst bs=64K: the trailing TOC, also after a failure
                    J->>IO: rewind(nst), always; eject(nst) after a good write
                    IO->>K: MTREW, MTOFFL
                end
                J->>W: then: each TOC into the library once it is on the tape
                J->>L: JOB START and END of each step (INFO)
            deactivate J
            deactivate S
        end
    end
```

## `POST /host/drives/{drive}/restore`

The restore continues the look of the drive, as the [write](#post-hostdrivesdrivewrite) does, and needs only the
target and the passphrase: the rest is in the TOC the look kept. A new job starts from it, so the look stays open for
the next request. Everything it refuses is answered at once and queues nothing.

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Objects
        participant LK as ReadJob (the look)
        participant R as ReadJob (the restore)
        participant F as File
        participant D as TapeDrive
        participant TOC as TableOfContent
    end
    box transparent Execution
        participant J as Job
        participant S as JobScheduler
        participant IO as TD_Ioctl
        participant L as Log
    end
    box transparent Kernel
        participant K as st driver and drive
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The request, find the drive, the body
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: POST /host/drives/{drive}/restore {target, passphrase, validate}
            activate T
                T->>H: restore(drive, the JSON or None)
                activate H
                    H->>H: _drive(drive): _seen()
                    opt no snapshot yet
                        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
                    end
                    H-->>T: 404 No such drive: unknown index, or the drive is gone (kept)
                    H->>H: _wrongBody(): an object of its fields only, a target, each field of its type
                    H-->>T: 400 Restore refused: the body is no JSON object, unknown field ..., no target, validate must be true or false (kept)
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,J: 2. The look, the passphrase, the target, and the job queued, under the lock
        rect rgba(250,150,50,0.25)
                    H-->>H: _orders(): the drive is released, reserve takes it back; it is not asked
                    H->>+J: Occupied(drive id)
                    J-->>H: true: the drive has orders
                    J->>-H: false
                    H->>H: _running(): the job of the last request of the drive is still running
                    H->>LK: the look of the drive (looks): its tape, its state, header.body_cipher
                    LK-->>H: none, or of another tape object: the leading TOC of this tape is not read yet
                    LK-->>H: FAILED: its reason, change the tape or format it
                    LK->>H: OPEN
                    H-->>T: 400 Restore refused: the tape is encrypted (cipher), it needs a passphrase; or it is plain and takes none (kept)
                    H->>R: ReadJob.after(look, target): the TOC, header and fingerprint the look kept
                    H->>R: queue(passphrase, validate)
                    activate R
                        R->>TOC: open(the kept leading TOC, passphrase)
                        TOC-->>R: TOC_WrongPassphrase
                        R-->>H: 400 Restore refused: wrong passphrase
                        TOC->>R: the plan: header, every file with its key
                        R-->>H: ValueError: the write of this tape failed, the tape is blank
                        R->>TOC: stopped(library, header)
                        TOC-->>H: ValueError: the tape is not valid, the write did not end or failed (the TOC library)
                        R->>R: _check(): every key, no file in the target yet
                        R->>J: Run(findmnt -T target): free space
                        R-->>H: ValueError: a file exists in the target, the target is too small
                        R->>F: File.Restore(entry, target) per file: inside the target, made empty
                        F-->>H: ValueError, OSError: outside the target, cannot be made; those made before are removed
                        opt validate is false
                            R->>F: checksum type NONE: nothing in the pipe, nothing to compare
                        end
                        R->>+J: NewList(fingerprint): the job of the tape
                        J-->>R: JobBusy: a job of the tape runs; the target files made are removed
                        J->>-R: runlist
                        R->>D: Rewind(), Read(first TOC): known already, read again, the tape may have been swapped since the look
                        R->>J: Add(true, after the read, prepare _sameTape): CHECK; every file read after it
                        R->>F: Read(drive, target, checksum) per file
                        F->>D: Read(): dd | openssl -d | tee target | openssl sha256
                        R->>D: Read(last TOC)
                        R->>J: Add(true, after the read, prepare _lastToc): CHECK
                        R->>F: Validate(after the CHECK, the value comes from the last TOC) per file
                        R->>D: Rewind(always)
                        R->>J: Add(true, always, prepare _closing): CLOSE
                        activate D
                            D->>J: Add() each, tape = drive id; the drive keeps the entries
                            D->>L: TAPE REWIND QUEUED (INFO)
                        deactivate D
                        R->>R: keeps its entries, the files keep theirs; validate false: a message
                    deactivate R
                    H->>H: requests[drive id] = (restore, the job); the look stays OPEN
        end
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 3. The answer, the restore is not waited for
        rect rgba(80,170,80,0.25)
                    H-->>T: 409 Restore refused: the reason (kept)
                    H->>T: 202 Restore queued (kept)
                deactivate H
                T->>L: REST POST status elapsed_ms (INFO)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
    rect rgba(128,128,128,0.12)
        Note over R,K: 4. Later: the scheduler runs the steps of the drive in order
        rect rgba(10,140,210,0.22)
            activate S
            S->>J: Refresh() every 500 ms under Job.lock
            activate J
                rect rgba(130,100,160,0.3)
                    J->>IO: rewind(nst), in a CallCommand thread
                    IO->>K: MTREW
                    J->>K: dd if=nst: the leading TOC
                    J->>R: prepare: _sameTape(), the CHECK: the leading TOC is the one the look read
                    R-->>J: another one, a tape swapped since: JobStop, REFUSED with a message (WARNING), no file is read, the close removes the target files, recheck(): the heartbeat looks at the new tape
                    J->>K: dd if=nst | openssl -d > target, the checksum in the same pipe: per file
                    K-->>J: a read fails: FAILED, Reading file stopped after n of size bytes: the write was stopped, or the drive cannot read it
                    J->>K: dd if=nst: the trailing TOC
                end
                J->>R: prepare: _lastToc(): a TOC, same passphrase, same plan, COMPLETE; the checksums of the files
                R-->>J: RuntimeError: the tape is not valid, the files must not be trusted
                J->>F: per file: the checksum made in the pipe against that of the last TOC: IDLE or MISMATCH
                rect rgba(130,100,160,0.3)
                    J->>IO: rewind(nst), always
                    IO->>K: MTREW
                end
                J->>R: prepare: _closing(): the passphrase is dropped
                J->>R: then: both TOCs, opened, into the library
                J->>L: JOB START and END of each step (INFO)
            deactivate J
            deactivate S
        end
    end
```

## `POST /host/drives/{drive}/format`

A format needs no look: it is meant for a tape without a usable TOC. It asks for nothing, whoever asks for it has
decided. The fingerprint is decided when the drive gets to the TOC, so the request waits for nothing.

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Objects
        participant FJ as FormatJob
        participant D as TapeDrive
        participant CM as CartridgeMemory
        participant TOC as TableOfContent
    end
    box transparent Execution
        participant J as Job
        participant S as JobScheduler
        participant IO as TD_Ioctl
        participant L as Log
    end
    box transparent Kernel
        participant K as st driver and drive
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The request, find the drive; there is no body
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: POST /host/drives/{drive}/format
            activate T
                T->>H: format(drive)
                activate H
                    H->>H: _drive(drive): _seen()
                    opt no snapshot yet
                        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
                    end
                    H-->>T: 404 No such drive: unknown index, or the drive is gone (kept)
                    H->>FJ: FormatJob(drive, tocDir)
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,K: 2. The rule, and the job queued, under the lock
        rect rgba(250,150,50,0.25)
                    H-->>H: _orders(): the drive is released, reserve takes it back; it is not asked
                    H->>+J: Occupied(drive id)
                    J-->>H: true: the drive has orders, it is not asked
                    J->>-H: false
                    H->>H: _running(): the job of the last request of the drive is still running
                    H->>FJ: queue()
                    activate FJ
                        FJ->>D: requireTape()
                        activate D
                            D->>D: refresh(), as for one drive
                            rect rgba(130,100,160,0.3)
                                D->>+IO: ask status(), maybe ready()
                                IO->>+K: MTIOCGET, TEST UNIT READY
                                K->>-IO: gstat, dsreg, sense
                                IO->>-D: the tape
                            end
                            D->>D: Tape.of(status, sense), always anew
                            D->>CM: read()
                            CM->>J: Add(READ_ATTRIBUTES), queued: it is done when the drive gets to the TOC
                            D-->>L: TAPE JOB REFUSED (WARNING)
                            D-->>FJ: ValueError: no tape, not loaded, not ready
                        deactivate D
                        FJ-->>H: ValueError: write protected
                        FJ->>+J: NewList(host/drive id): a list of the drive, the drives format side by side
                        J-->>FJ: JobBusy: another job of the drive runs (the check of a look)
                        J->>-FJ: runlist
                        FJ->>D: Rewind(), Write(first TOC, prepare _seal, then _keep), Rewind(always)
                        activate D
                            D->>J: Add() each, tape = drive id; the drive keeps the entries
                            D->>L: TAPE REWIND QUEUED (INFO), twice
                        deactivate D
                        FJ->>J: Add(true, after the rewind, always, prepare _claim): CHECK
                        FJ->>FJ: keeps the four entries
                    deactivate FJ
                    H->>H: requests[drive id] = (format, the job); the look is dropped: the format replaces the TOC
        end
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 3. The answer, the format is not waited for
        rect rgba(80,170,80,0.25)
                    H-->>T: 409 Format refused: the drive is released, the drive has orders, its job is still running, another job of the drive runs, no tape, not loaded, not ready, write protected (kept)
                    H->>T: 202 Format queued (kept)
                deactivate H
                T->>L: REST POST status elapsed_ms (INFO)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
    rect rgba(128,128,128,0.12)
        Note over FJ,K: 4. Later: the scheduler runs the steps of the drive in order
        rect rgba(10,140,210,0.22)
            activate S
            S->>J: Refresh() every 500 ms under Job.lock
            activate J
                rect rgba(130,100,160,0.3)
                    J->>IO: readAttributes(nst), the chip read requireTape() queued
                    IO->>K: READ ATTRIBUTE
                    J->>IO: rewind(nst), in a CallCommand thread
                    IO->>K: MTREW
                end
                J->>FJ: prepare: _seal()
                activate FJ
                    FJ->>CM: known, fingerprint: the read is done
                    FJ-->>L: TAPE FORMAT (WARNING): the chip holds what is no fingerprint, only the TOC gets one
                    FJ->>TOC: TOC_Header(the fingerprint of the chip, else a new one): BLANK, no files, plain; seal()
                    FJ->>J: the sealed TOC fed to the write
                deactivate FJ
                rect rgba(130,100,160,0.3)
                    J->>K: dd of=nst bs=64K: the BLANK TOC; what was behind it is gone
                    K-->>J: an error: the runlist is aborted, the closing rewind runs, the job is FAILED with what dd said
                    J->>IO: rewind(nst), always
                    IO->>K: MTREW
                end
                J->>FJ: then: the TOC into the library once it is on the tape
                J->>FJ: prepare: _claim(), the CHECK
                activate FJ
                    FJ->>CM: the TOC is on the tape, the chip is known and empty?
                    FJ->>CM: format(runlist, the fingerprint of the TOC)
                    CM->>J: Add(WRITE_ATTRIBUTES), part of the job: it is RUNNING until that is done
                    FJ-->>FJ: a chip that holds anything is never written
                deactivate FJ
                rect rgba(130,100,160,0.3)
                    J->>IO: writeAttributes(nst), readAttributes(nst)
                    IO->>K: WRITE ATTRIBUTE, READ ATTRIBUTE
                    K-->>IO: refused, or not kept: a message, the format is COMPLETED all the same
                end
                J->>L: JOB START and END of each step (INFO)
            deactivate J
            deactivate S
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,L: 5. Later: the heartbeat looks again (the heartbeat, phase 3): OPEN with the BLANK header, a write can follow
    end
```

## `POST /host/drives/{drive}/benchmark`

The block size benchmark ([BlockSizeBenchmark](backend/BlockSizeBenchmark.md)) needs no look either and asks for
nothing. It overwrites the tape from its begin: the tape needs a format after it.

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Objects
        participant B as BlockSizeBenchmark
        participant D as TapeDrive
        participant CM as CartridgeMemory
    end
    box transparent Execution
        participant J as Job
        participant S as JobScheduler
        participant IO as TD_Ioctl
        participant L as Log
    end
    box transparent Kernel
        participant K as st driver and drive
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The request, find the drive, the body
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: POST /host/drives/{drive}/benchmark {seconds, blocksizes}, both optional
            activate T
                T->>H: benchmark(drive, the JSON, {} without a body, None if it is no JSON)
                activate H
                    H->>H: _drive(drive): _seen()
                    opt no snapshot yet
                        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
                    end
                    H-->>T: 404 No such drive: unknown index, or the drive is gone (kept)
                    H->>H: _wrongBody(): an object of its fields only, seconds a whole number above 0, blocksizes a non-empty list of them
                    H-->>T: 400 Benchmark refused: the body is no JSON object, unknown field ..., seconds or blocksizes are wrong (kept)
                    H->>H: 120 s unless given, every candidate unless given; KiB to bytes
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,K: 2. The rule, the benchmark made and queued, under the lock
        rect rgba(250,150,50,0.25)
                    H-->>H: _orders(): the drive is released, reserve takes it back; it is not asked
                    H->>+J: Occupied(drive id)
                    J-->>H: true: the drive has orders, it is not asked
                    J->>-H: false
                    H->>H: _running(): the job of the last request of the drive is still running
                    H->>B: BlockSizeBenchmark(drive, seconds, candidates)
                    activate B
                        B->>D: refreshTape(): a tape may have been inserted since
                        activate D
                            rect rgba(130,100,160,0.3)
                                D->>+IO: ask status(), maybe ready()
                                IO->>+K: MTIOCGET, TEST UNIT READY
                                K->>-IO: gstat, dsreg, sense
                                IO->>-D: the tape
                            end
                            D->>D: Tape.of(status, sense), always anew
                            D->>CM: read()
                            CM->>J: Add(READ_ATTRIBUTES), queued: from now on the drive has orders and is not asked again
                        deactivate D
                        B->>B: bytes per candidate: seconds times the ideal rate of the tape type (100 MB/s if unknown)
                    deactivate B
                    H->>B: queue()
                    activate B
                        B->>D: requireTape(): the tape found above
                        D-->>B: ValueError: no tape, not loaded, not ready
                        B-->>H: ValueError: write protected
                        B->>+J: NewList(host/drive id): a list of the drive, the drives measure side by side
                        J-->>B: JobBusy: another job of the drive runs (the check of a look)
                        J->>-B: runlist
                        loop each candidate
                            B->>D: Rewind(always), WriteRandom(size, block size, after the rewind, always)
                        end
                        B->>D: Rewind(always)
                        activate D
                            D->>J: Add() each, tape = drive id; the drive keeps the entries
                            D->>L: TAPE REWIND QUEUED (INFO), once per candidate and once more
                        deactivate D
                        B->>B: keeps every entry, and the write of each block size
                    deactivate B
                    H->>H: requests[drive id] = (benchmark, the job); the look is dropped: the tape loses its TOC
        end
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 3. The answer, the benchmark is not waited for
        rect rgba(80,170,80,0.25)
                    H-->>T: 409 Benchmark refused: the drive is released, the drive has orders, its job is still running, another job of the drive runs, no tape, not loaded, not ready, write protected (kept)
                    H->>T: 202 Benchmark queued (kept)
                deactivate H
                T->>L: REST POST status elapsed_ms (INFO)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
    rect rgba(128,128,128,0.12)
        Note over B,K: 4. Later: the scheduler runs the steps of the drive in order; each is a closing step
        rect rgba(10,140,210,0.22)
            activate S
            S->>J: Refresh() every 500 ms under Job.lock
            activate J
                rect rgba(130,100,160,0.3)
                    J->>IO: readAttributes(nst), the chip read the constructor queued
                    IO->>K: READ ATTRIBUTE
                    loop each candidate
                        J->>IO: rewind(nst), in a CallCommand thread
                        IO->>K: MTREW
                        J->>K: openssl enc -aes-128-ctr < /dev/zero | dd of=nst bs=candidate status=progress
                        K-->>J: an error: this block size is left out, the next one runs
                    end
                    J->>IO: rewind(nst)
                    IO->>K: MTREW
                end
                J->>L: JOB START and END of each step (INFO)
            deactivate J
            deactivate S
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,B: 5. Later: whoever asks for the job (GET .../job)
        rect rgba(10,140,210,0.22)
            H->>B: _asdict()
            activate B
                B->>B: the rate of each write that completed: the slope of the progress of dd, without the first 20 s and the last 5 s
                B->>B: the pick: the smallest block size with 90 % of the ideal rate, 64K only if nothing bigger works
                B-->>B: FAILED: nothing could be measured, the note says so, the pick is 128K, messages what the first write said
                B-->>B: CANCELLED, ABORTED: messages says so, and that the tape needs a format
                B->>H: runlist, state, drive, ideal_mib_s, bytes_per_candidate, results, blocksize, note, messages
            deactivate B
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,L: 6. Later: the heartbeat looks again (the heartbeat, phase 3): FAILED, the tape needs a format
    end
```

## `POST /host/drives/{drive}/cancel`, `abort`

One method, `end(drive, abort)`; the body of a request is not read. It ends the job of the last request of the drive,
else the heartbeat's look at its TOC: a `ReadJob`, `WriteJob`, `FormatJob` or `BlockSizeBenchmark`, drawn as one. A
cancel ends it cleanly, an abort at once, the emergency stop. The answer does not wait for the end, `job` shows it.

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Objects
        participant JB as the job
        participant D as TapeDrive
        participant TOC as TableOfContent
    end
    box transparent Execution
        participant J as Job
        participant S as JobScheduler
        participant CO as Command
        participant L as Log
    end
    box transparent Kernel
        participant K as st driver and drive
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The request, find the drive; there is no body
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: POST /host/drives/{drive}/cancel, abort
            activate T
                T->>H: end(drive, abort)
                activate H
                    H->>H: _drive(drive): _seen()
                    opt no snapshot yet
                        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
                    end
                    H-->>T: 404 No such drive: unknown index, or the drive is gone (kept)
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,K: 2. The job found and ended, under the lock: it cannot end meanwhile, nothing starts
        rect rgba(250,150,50,0.25)
                    H->>H: the job of the last request of the drive, else its look: the first one that is RUNNING
                    H-->>H: none: no job of the drive runs
                    H->>JB: cancel(abort)
                    activate JB
                        JB-->>H: ValueError: The job is not running (never from Host, it looked under the same lock)
                        JB->>JB: ended = CANCELLED or ABORTED; an abort of a restore forgets the passphrase
                        JB->>J: Cancel(its entries, keep: the closing steps for a cancel, none for an abort)
                        activate J
                            J->>J: a finished entry, a kept closing step: left as they are
                            J->>J: a waiting entry: FAILED, ended, cancelled on request, it never runs
                            J->>J: a running call (rewind, eject, the chip): it cannot be interrupted, it is waited for
                            rect rgba(130,100,160,0.3)
                                J->>CO: kill(), a running process (dd, openssl, a checksum); the entry is ended
                                activate CO
                                    CO->>K: SIGTERM to its process group, SIGKILL after 100 ms
                                    CO-->>J: still there after another 100 ms (uninterruptible sleep): given up, it runs until it is gone
                                    CO->>J: ended
                                deactivate CO
                            end
                            J->>L: JOB CANCEL (WARNING): why, how many running entries ended, how many closing steps kept
                        deactivate J
                        JB->>D: a cancelled write whose first TOC ran: Rewind(always), Write(CANCELLED TOC, prepare _cancelledToc, then _keep), Rewind(always)
                        activate D
                            D->>J: Add() each, tape = drive id; the drive and the job keep the entries
                        deactivate D
                    deactivate JB
        end
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 3. The answer, the end is not waited for
        rect rgba(80,170,80,0.25)
                    H-->>T: 409 Cancel refused, Abort refused: no job of the drive runs (kept)
                    H->>T: 202 Cancel queued, Abort queued (kept)
                deactivate H
                T->>L: REST POST status elapsed_ms (INFO)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
    rect rgba(128,128,128,0.12)
        Note over JB,K: 4. Later: the scheduler takes the ends over and runs the closing steps of a cancel
        rect rgba(10,140,210,0.22)
            activate S
            S->>J: Refresh() every 500 ms under Job.lock
            activate J
                J->>CO: status(): the killed process has ended
                J->>L: JOB END of the killed step (WARNING): FAILED, ended on request
                rect rgba(130,100,160,0.3)
                    J->>K: a cancel: the kept closing steps in order, the rewind of a look, a restore, a format or a benchmark
                end
                J->>JB: the close of a restore, the check of a look
                JB->>JB: a cancelled restore removes the files not read to their end, those read stay, UNCHECKED
                rect rgba(130,100,160,0.3)
                    J->>K: a cancelled write: rewind
                end
                J->>JB: prepare: _cancelledToc()
                activate JB
                    JB->>TOC: empty(drive, the fingerprint of the tape, CANCELLED): no files, plain; seal()
                    JB->>J: the sealed TOC fed to the write
                deactivate JB
                rect rgba(130,100,160,0.3)
                    J->>K: dd of=nst bs=64K: the CANCELLED TOC at the begin of the tape, it hides every file behind it
                    K-->>J: an error: the job is FAILED, the tape is not valid
                    J->>K: rewind
                end
                J->>JB: then: _keep(cancelled), the CANCELLED TOC into the library
                J->>L: JOB START and END of each step (INFO)
            deactivate J
            deactivate S
            D->>J: takes its steps over (the heartbeat): one that never ran or was ended says nothing about the drive; after a killed one the tape is not at its begin
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,L: 5. Later: the heartbeat looks again (the heartbeat, phase 3): after a cancelled write OPEN with the CANCELLED header, after an aborted one the plan of the leading TOC and, from the TOC library, that the tape is not valid
    end
```

## `GET /host/mounts`

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Execution
        participant L as Log
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The mounts of the last beat
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: GET /host/mounts
            activate T
                T->>H: mounts()
                activate H
                    H->>H: _seen()
                    opt no snapshot yet
                        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
                    end
                    H->>T: 200 timestamp, mounts (kept)
                deactivate H
                T->>L: REST GET /host/mounts 200 elapsed_ms (DEBUG)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
```

## `GET /host/jobs`

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Execution
        participant J as Job
        participant L as Log
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The request
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: GET /host/jobs
            activate T
                T->>H: jobs()
                activate H
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,L: 2. The registry, a read that drives the deadlines
        rect rgba(250,150,50,0.25)
                    H->>J: Lists()
                    activate J
                        loop each urgent entry
                            J->>J: _checkUrgent(): take over a finished ask
                            J-->>J: one past its deadline: given up, KILLED
                            opt it finished or was given up
                                J->>L: JOB END (DEBUG)
                            end
                        end
                        J->>J: queue and urgent entries by caller, state per caller: RUNNING, else FAILED, else COMPLETED
                        J->>H: caller, state, entries with their commands
                    deactivate J
        end
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 3. The answer
        rect rgba(80,170,80,0.25)
                    H->>T: 200 JSON
                deactivate H
                T->>L: REST GET /host/jobs 200 elapsed_ms (DEBUG)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
```

## `GET /host/errors`

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Execution
        participant J as Job
        participant EA as ErrorArchive
        participant L as Log
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The request
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: GET /host/errors
            activate T
                T->>H: errors()
                activate H
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,L: 2. The archive, a read that archives first
        rect rgba(250,150,50,0.25)
                    H->>J: Errors()
                    activate J
                        loop each urgent entry
                            J->>J: _checkUrgent(): take over a finished ask
                            J-->>J: one past its deadline: given up, KILLED
                        end
                        J->>J: _archiveFailed(): lists whose entries have all finished and one failed, once each
                        loop each new failed list
                            J->>+EA: add(caller, entries, failed)
                            EA->>EA: the same failure of the same caller counts up, at most 200
                            deactivate EA
                        end
                        J->>+EA: list()
                        EA->>-J: id, caller, count, first, last, errors, entries
                        J->>H: the errors, the latest at the end
                    deactivate J
        end
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 3. The answer
        rect rgba(80,170,80,0.25)
                    H->>T: 200 JSON
                deactivate H
                T->>L: REST GET /host/errors 200 elapsed_ms (DEBUG)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
```

## `DELETE /host/errors`

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Execution
        participant J as Job
        participant EA as ErrorArchive
        participant L as Log
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The request
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: DELETE /host/errors
            activate T
                T->>H: deleteErrors()
                activate H
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,EA: 2. Clear the archive
        rect rgba(250,150,50,0.25)
                    H->>+J: Forget()
                    J->>+EA: clear()
                    EA->>-J: how many
                    J->>-H: count
        end
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 3. The answer
        rect rgba(80,170,80,0.25)
                    H->>L: REST DELETE_ERRORS, count (INFO)
                    H->>T: 200 count errors deleted (kept)
                deactivate H
                T->>L: REST DELETE /host/errors 200 elapsed_ms (INFO)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
```

## `DELETE /host/errors/{error_id}`

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Execution
        participant J as Job
        participant EA as ErrorArchive
        participant L as Log
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The request
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: DELETE /host/errors/{error_id}
            activate T
                T->>H: deleteError(error_id)
                activate H
        end
    end
    rect rgba(128,128,128,0.12)
        Note over H,EA: 2. Delete one error
        rect rgba(250,150,50,0.25)
                    H->>+J: Forget(error_id)
                    J->>+EA: delete(error_id)
                    EA->>-J: found
                    J-->>H: 0: no such error
                    J->>-H: 1
        end
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 3. The answer
        rect rgba(80,170,80,0.25)
                    H-->>T: 404 No such error (kept)
                    H->>L: REST DELETE_ERROR error_id (INFO)
                    H->>T: 200 Error deleted (kept)
                deactivate H
                T->>L: REST DELETE status elapsed_ms (INFO)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
```

## `GET /host/version`

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Execution
        participant L as Log
    end
    rect rgba(128,128,128,0.12)
        Note over C,H: 1. The version of the backend
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: GET /host/version
            activate T
                T->>H: version()
                activate H
                    H->>H: Version._asdict(): name, version, word
                    H->>T: 200 JSON (kept)
                deactivate H
                T->>L: REST GET /host/version 200 elapsed_ms (DEBUG)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
```

## `GET /host/log`

```mermaid
sequenceDiagram
    actor C as Client
    box transparent Entry point
        participant T as tbkd.py
    end
    box transparent Requests
        participant H as Host
    end
    box transparent Execution
        participant L as Log
    end
    rect rgba(128,128,128,0.12)
        Note over C,L: 1. The kept log entries after a number
        rect rgba(80,170,80,0.25)
            activate C
            C->>T: GET /host/log?after=n
            activate T
                T->>H: log(after, 0 if not given)
                activate H
                    H-->>T: 400 after is no number
                    H->>+L: entries(n)
                    L->>-H: the kept entries numbered above n, the oldest first, at most 10000
                    H->>T: 200 JSON
                deactivate H
                T->>L: REST GET /host/log status elapsed_ms (DEBUG)
                T->>C: the answer
            deactivate T
            deactivate C
        end
    end
```

Not drawn: the start and the stop of tbkd ([tbkd](tbkd.md), [Host](backend/Host.md)).

## Findings

What the diagrams show, the weightiest first. Each finding is a TODO of the module where it would be fixed; a fixed
one keeps its number and says how.

1. **Job.lock is held while the drive answers.** The heartbeat (`Host._tapeDrives()`), `rewind()`, `eject()`,
   `load()` (`_tapeNow()`), `toc()` and `write()` (`requireTape()`), `reservation()` and `drive()` after a load ask the drive
   inside `with Job.lock`, so that
   the scheduler starts no `dd` on that drive between the look and the question. The lock is global: while a drive
   answers (milliseconds normally, up to 2 s per question for one that does not), the scheduler starts nothing on any
   drive and takes over no result, and `jobs`, `errors` and the requests of every other drive wait. A write on
   another drive gets its next file late. Seen in: [the heartbeat](#the-heartbeat), phases 2 and 3;
   [rewind](#post-hostdrivesdriverewind), [eject](#post-hostdrivesdriveeject), [load](#post-hostdrivesdriveload),
   [release, reserve](#post-hostdrivesdriverelease-reserve), [toc](#post-hostdrivesdrivetoc) and
   [one drive](#get-hostdrivesdrive), phase 2; [write](#post-hostdrivesdrivewrite), phase 4.
   Direction: a guard per drive that the scheduler respects, instead of the global lock.
2. **Fixed: a chip read gave the drive orders but no state.** The drive took its state from its own steps, a chip
   read is queued by `CartridgeMemory`; it said `IDLE` while it refused with "the drive has orders". Now the state is
   what the queue holds for the drive, whoever queued it (`Job.Orders()`, the entries `Occupied()` sees): `QUEUED`,
   then `READ_ATTRIBUTES` ([TapeDrive](backend/TapeDrive.md)).
3. **The state is taken over on every read.** `TapeDrive.state` and `TapeDrive.tape` call `refresh()`, every field of
   `CartridgeMemory` calls `_refresh()`. A rewind, eject or load refreshes the drive twice, so does describing it,
   the heartbeat three times per drive; every refresh walks the queue once for the orders of the drive. Seen in:
   [rewind](#post-hostdrivesdriverewind), phase 2; [one drive](#get-hostdrivesdrive), phase 2;
   [the heartbeat](#the-heartbeat), phase 3. Direction: take over once per request and per beat; a property only
   reads.
4. **Reads that write.** `GET /host/jobs` and `GET /host/errors` take over finished asks, give up those past their
   deadline (`KILLED`, a JOB END entry in the log) and archive failed lists. While tbkd runs, the scheduler does the
   same every 500 ms (`Job.Refresh()`). Seen in: [jobs](#get-hostjobs), [errors](#get-hosterrors), phase 2.
   Direction: leave it to the scheduler, a GET only reads. `GET /host/drives/{drive}` asking which tape a finished
   load brought is on purpose ([Host](backend/Host.md)).
5. **Rewind, eject and load are one method three times.** `Host.rewind()`, `eject()` and `load()` differ only in the
   refused tape states and the step; so do their diagrams. Direction: one method and a table.
6. **`Job.Occupied()` up to four times under one lock.** `_orders()`, `refreshTape()` and every `_ask()` check it
   again, and each walks the whole queue, which still holds the entries of the last job. Seen in:
   [rewind](#post-hostdrivesdriverewind), phase 2. Direction: check once, under the lock that is held anyway.
7. **`RESERVED` cannot come from a rewind, eject or load.** `TD_Ioctl._guarded()` gives it for a refused `SG_IO`
   only; the three steps use `MTIOCTOP`. `TD_State.RESERVED` and its entry in `TapeDrive.FAILURES` are never reached.
   What a reservation conflict gives for the three steps is not tried on a drive. Seen in:
   [rewind](#post-hostdrivesdriverewind), phase 5.
8. **Gone: a planned path was an ERROR in the log.** `log_request()` logs every status of 500 or more as ERROR, the
   501 of the planned paths included. `cancel` and `abort` are built, no path answers 501 any more.
9. **Fixed: the heartbeat depended on its order.** The result of a rewind, eject or load lived only in the job
   registry, the drives had to take it over before `Recycle(host/poll)` removed it. Now a drive keeps the entries of
   its steps until it has taken them over, as a job keeps its own (`ReadJob`): the registry may forget them in any
   order ([TapeDrive](backend/TapeDrive.md)).
10. **Two heartbeats.** `GET /host` (`Host.heartbeat()`) is a reachability probe; the heartbeat is the thread of
    `beat()`. Seen in: [`GET /host`](#get-host). Direction: another name for the method.
11. **Fixed: a step ended on request was an ERROR.** Its END was an ERROR and the drive took it over as its failure;
    after an abort the drive stayed `ERROR`. Now `Job.Cancel()` marks what it ends (`Entry.ended`): a WARNING, and
    the drive takes over only that the tape is no longer at its begin ([Job](backend/Job.md),
    [TapeDrive](backend/TapeDrive.md)).
12. **Fixed: JOB ABORT promised closing steps.** It was logged for a list a request ended, also for an abort, which
    keeps none. Now a list ended on request gets no ABORT line: CANCEL says what was ended and what was kept.
