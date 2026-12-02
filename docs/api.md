# REST API, path by path

Every path of [tbkd](tbkd.md) as a sequence diagram, from the request down to the kernel and back. The diagrams
show every hop the code makes, so a path that does more than it needs to is visible by its length. Swagger at
`/apidocs/` describes the request and the answers; this page describes what happens in between.

A new or changed path gets its diagram here in the same commit.

## How to read the diagrams

- **Participants** are grouped by the layers of [architecture.md](architecture.md): entry point, requests, objects,
  execution, kernel.
- `->>` is a call, `-->>` an answer. The steps are numbered, so a step can be named in a review.
- **Orange:** `Job.lock` is held. The scheduler starts nothing meanwhile, and every other request that needs the lock
  waits.
- **Blue:** later, in another thread (the scheduler, or whoever looks at the drive next).
- **ask:** `TapeDrive._ask()`, one question to the drive. It is an urgent entry of `Job` (caller `host/poll`), runs
  in a `CallCommand` thread and is given up after 2 s (`ASK_TIMEOUT`). It is never made while the drive has orders.
  The first diagram shows one in full; the others draw it as `ask` from `TapeDrive` to `TD_Ioctl`.
- **(kept):** the answer is kept as `last_response` and shown in `GET /host/status`.
- `Job` logs every entry with QUEUE (DEBUG), START and END; the diagrams draw START and END of the drive steps.
- **First look:** every path that reads the snapshot (`Host._seen()`) or names a drive (`Host._drive()`) makes the
  first heartbeat itself if the heartbeat thread has not looked yet, or waits for it.
- Every request starts with Flask's `before_request` (the clock) and ends with `after_request`: one log entry in the
  domain `REST`, DEBUG for a GET, INFO for a change, ERROR for a status of 500 or more. Flask answers by itself, without
  `Host`: 404 for a path it does not know (also a negative `{drive}` or `{count}`, `<int:...>` takes no sign), 500 with
  the traceback in the log if `Host` raises.

| Path | Host | Snapshot | Job.lock | Asks the drive | Queues | Kept |
|------|------|----------|----------|----------------|--------|------|
| heartbeat, every 30 s | `beat()` | makes it | yes | every idle drive | chip read of a new tape | |
| `GET /` | `greeter()` | | | | | yes |
| `GET /host` | `heartbeat()` | | | | | |
| `POST /host/threadlimit/{count}` | `setThreadlimit()` | | | | | yes |
| `GET /host/debug` | `debug()` | | | | | yes |
| `GET /host/status` | `status()` | reads | | | | |
| `GET /host/drives` | `drives()` | reads | | | | yes |
| `GET /host/drives/{drive}` | `drive()` | reads | yes | after a load | chip read after a load | 404 |
| `POST .../rewind`, `eject`, `load` | `rewind()`, `eject()`, `load()` | reads | yes | status, ready | the step; chip read of a new tape | yes |
| `POST .../release`, `reserve` | `reservation()` | reads | yes | release or reserve, reservation | | yes |
| `POST .../toc`, `write`, `restore`, `format`, `benchmark`, `cancel`, `abort`, `GET .../job` | `planned()` | reads | | | | yes |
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
    autonumber
    box rgba(128,128,128,0.08) Objects
        participant D as TapeDrive
    end
    box rgba(128,128,128,0.08) Execution
        participant J as Job
        participant CC as CallCommand thread
        participant IO as TD_Ioctl
        participant L as Log
    end
    box rgba(128,128,128,0.08) Kernel
        participant K as st driver and drive
    end
    D->>J: Occupied(drive id)
    alt the drive has orders
        J-->>D: true, nothing is asked: a question between two dd makes the next one fail with EBUSY
    else idle
        D->>J: Run(CallCommand(question, nst), 2000 ms)
        J->>J: Add(urgent): an entry of host/poll, outside the queue and the thread limit
        J->>CC: start()
        J->>L: JOB START (DEBUG)
        CC->>IO: question(nst)
        IO->>K: open O_RDONLY O_NONBLOCK, ioctl, close
        K-->>IO: answer, or errno
        IO-->>CC: result, or TD_Error with its exit code
        loop every 2 ms until the entry is finished, under Job.lock
            J->>CC: status()
            opt 2 s are over
                J->>J: KILLED: the thread is given up, it runs on until the drive answers
            end
        end
        J->>L: JOB END (DEBUG)
        J-->>D: the finished CallCommand
        alt exit code 0
            D->>D: the result
        else failed, and the ask reports (not for reservation and ready)
            D->>D: error = stderr, or no answer within 2 s
            D->>L: TAPE ASK FAILED (WARNING), once per error
        end
    end
```

## The heartbeat

Not a path, but `status`, `drives` and `mounts` answer from what it saw, and the first request may make it.

```mermaid
sequenceDiagram
    autonumber
    box rgba(128,128,128,0.08) Requests
        participant H as Host (heartbeat thread)
    end
    box rgba(128,128,128,0.08) Objects
        participant P as TD_Pool
        participant D as TapeDrive (each)
        participant TP as Tape
        participant CM as CartridgeMemory
    end
    box rgba(128,128,128,0.08) Execution
        participant J as Job
        participant IO as TD_Ioctl
        participant L as Log
    end
    box rgba(128,128,128,0.08) Kernel
        participant K as sysfs, st, sg, drive
        participant OS as host OS
    end
    loop every 30 s (HEARTBEAT) until stop()
        H->>H: beat(): takes _beating, one look at a time
        rect rgba(255,165,0,0.18)
            Note over H,J: _takeOver(), under Job.lock
            loop each drive
                H->>D: refresh()
                D->>J: Get(entry), for each of its steps
                J-->>D: entry states
                opt a step finished since the last look
                    D->>TP: rewound(), loaded(), moved() or a new Tape
                end
            end
        end
        rect rgba(255,165,0,0.18)
            H->>J: Recycle(host/poll)
            J->>J: check the urgent entries, archive failed lists, drop the finished entries of host/poll
            Note over H,J: rewind, eject, load, chip reads and every ask belong to host/poll,<br>so the drives take over their results first (_takeOver)
        end
        rect rgba(255,165,0,0.18)
            Note over H,K: _gather(), under Job.lock
            alt first beat
                H->>P: TD_Pool()
            else
                H->>P: gatherDrives()
            end
            P->>K: list scsi_tape/nst*, read wwid, vendor, model, scsi_generic
            K-->>P: devices
            P->>P: paths with one wwid are one drive, a drive keeps its index, a gone one leaves None
            opt a drive that is new, or has other paths
                P->>D: TapeDrive(paths, wwid, reserve=True)
                D->>K: sysfs vendor, model
                D->>IO: ask serial()
                IO->>K: INQUIRY page 0x80
                D->>IO: ask reservation()
                IO->>K: PR IN READ KEYS, READ RESERVATION
                D->>IO: ask reserve()
                IO->>K: PR OUT REGISTER AND IGNORE, PR OUT RESERVE exclusive
                D->>IO: ask reservation()
                IO->>K: PR IN READ KEYS, READ RESERVATION
                D->>L: TAPE RESERVE COMPLETED (INFO) or REFUSED (WARNING)
                D->>IO: ask status()
                IO->>K: MTIOCGET
                opt not online and a cartridge is in
                    D->>IO: ask ready()
                    IO->>K: TEST UNIT READY
                end
                D->>TP: Tape.of(status, sense)
                opt ONLINE or WRITE_PROTECT
                    D->>CM: read()
                    CM->>J: Add(READ_ATTRIBUTES, tape = drive id), queued
                end
                alt set up
                    D->>L: TAPE FOUND (DEBUG)
                    D-->>P: the drive, at the end of drives, or at its old place
                else the constructor raised
                    P->>L: TAPE SETUP FAILED (ERROR), once, and an ERROR message
                    P->>P: no place yet, or None at its old place
                end
            end
            opt the search failed
                H->>L: TAPE SEARCH FAILED (ERROR), once, the known drives stay
            end
        end
        loop each drive, a gone one (None) is skipped
            rect rgba(255,165,0,0.18)
                Note over H,K: _poll() and _describe(), under Job.lock while the drive is asked
                H->>D: poll()
                D->>D: refresh(), as above
                alt the drive has orders
                    D-->>H: nothing is asked
                else idle
                    opt serial unknown
                        D->>K: sysfs vendor, model
                        D->>IO: ask serial(), reservation()
                        IO->>K: INQUIRY page 0x80, PR IN
                    end
                    D->>IO: ask reservation()
                    IO->>K: PR IN READ KEYS, READ RESERVATION
                    opt nobody holds the drive and the operator did not release it
                        D->>IO: ask reserve(), reservation()
                        IO->>K: PR OUT REGISTER AND IGNORE, PR OUT RESERVE, PR IN
                        D->>L: TAPE RESERVE COMPLETED (INFO) or REFUSED (WARNING)
                    end
                    D->>IO: ask status()
                    IO->>K: MTIOCGET
                    opt not online and a cartridge is in
                        D->>IO: ask ready()
                        IO->>K: TEST UNIT READY
                    end
                    opt the tape differs (state, type, write protect)
                        D->>TP: Tape.of(status, sense)
                        D->>L: TAPE CHANGE (INFO)
                        opt ONLINE or WRITE_PROTECT
                            D->>CM: read()
                            CM->>J: Add(READ_ATTRIBUTES), queued
                        end
                    end
                end
                opt poll() raised
                    H->>L: TAPE ASK FAILED (ERROR), once per drive
                end
                H->>D: _asdict()
                D->>D: state: refresh(), tape: refresh()
                D->>CM: _asdict(): Job.Get(entry) per field while a chip step is pending
                D-->>H: the drive as a dict
            end
        end
        H->>OS: hostname, address (UDP connect, sends nothing), boot time
        H->>OS: cpu_percent (waits 100 ms), memory, load
        H->>J: Run(Command(findmnt -D -J -b), 2000 ms)
        J->>OS: findmnt
        OS-->>H: mounts, without tmpfs, devtmpfs, efivarfs
        H->>J: Summary(), Errors()
        J-->>H: jobs per caller, the number of errors
        H->>H: snapshot = all of it, replaced as a whole
    end
    Note over H,OS: an exception in a beat: REST HEARTBEAT FAILED (ERROR) with traceback, the next beat tries again
```

## `GET /`

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Execution
        participant L as Log
    end
    C->>T: GET /
    T->>H: greeter()
    H-->>T: 200 THIS IS A TBKD BACKEND! (kept)
    T-->>C: answer
    T->>L: REST GET / 200 elapsed_ms (DEBUG)
```

## `GET /host`

A reachability probe for the client. It has nothing to do with the heartbeat thread.

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Execution
        participant L as Log
    end
    C->>T: GET /host
    T->>H: heartbeat()
    H-->>T: 200, empty
    T-->>C: answer
    T->>L: REST GET /host 200 elapsed_ms (DEBUG)
```

## `POST /host/threadlimit/{count}`

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Execution
        participant J as Job
        participant L as Log
    end
    C->>T: POST /host/threadlimit/{count}
    T->>H: setThreadlimit(count)
    alt count below 1 or above the threads of the host
        H-->>T: 400 ThreadLimit out of range (kept)
    else
        H->>L: REST CHANGE thread limit, from, to (INFO)
        H->>J: limit = count, without the lock
        H-->>T: 200 ThreadLimit set (kept)
    end
    T-->>C: answer
    T->>L: REST POST status elapsed_ms (INFO)
```

## `GET /host/debug`

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Execution
        participant L as Log
    end
    C->>T: GET /host/debug
    T->>H: debug()
    alt Host.DEBUG is set
        H-->>T: 400, empty (kept)
    else
        H-->>T: 418 No Bugs found (kept)
    end
    T-->>C: answer
    T->>L: REST GET status elapsed_ms (DEBUG)
```

## `GET /host/status`

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Execution
        participant J as Job
        participant L as Log
    end
    C->>T: GET /host/status
    T->>H: status()
    H->>H: _asdict(): _seen()
    opt no snapshot yet
        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
    end
    H->>J: limit, without the lock
    H->>H: the snapshot without messages, thread_limit, last_response
    H-->>T: 200 JSON
    T-->>C: answer
    T->>L: REST GET /host/status 200 elapsed_ms (DEBUG)
```

## `GET /host/drives`

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Execution
        participant L as Log
    end
    C->>T: GET /host/drives
    T->>H: drives()
    H->>H: _seen()
    opt no snapshot yet
        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
    end
    alt no drives and no ERROR message
        H-->>T: 204 (kept)
    else
        H-->>T: 200 timestamp, tape_drives (null where a drive is gone), messages (kept)
    end
    T-->>C: answer
    T->>L: REST GET /host/drives status elapsed_ms (DEBUG)
```

## `GET /host/drives/{drive}`

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Objects
        participant D as TapeDrive
        participant TP as Tape
        participant CM as CartridgeMemory
    end
    box rgba(128,128,128,0.08) Execution
        participant J as Job
        participant IO as TD_Ioctl
        participant L as Log
    end
    box rgba(128,128,128,0.08) Kernel
        participant K as st driver and drive
    end
    C->>T: GET /host/drives/{drive}
    T->>H: drive(drive)
    H->>H: _drive(drive): _seen()
    opt no snapshot yet
        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
    end
    alt no drive at this index, or it is gone
        H-->>T: 404 No such drive (kept)
    else
        rect rgba(255,165,0,0.18)
            H->>D: _asdict()
            D->>D: state: refresh()
            D->>J: Get(entry), for each of its steps
            J-->>D: entry states
            opt a step finished since the last look
                D->>TP: rewound(), loaded(), moved() or a new Tape
            end
            opt a load has finished and the drive is idle
                D->>D: refreshTape()
                D->>J: Occupied(drive id)
                D->>IO: ask status()
                IO->>K: MTIOCGET
                IO-->>D: no tape, online, write protect, begin of tape, density
                opt not online and a cartridge is in
                    D->>IO: ask ready()
                    IO->>K: TEST UNIT READY
                    IO-->>D: sense
                end
                D->>TP: Tape.of(status, sense), loaded()
                opt ONLINE or WRITE_PROTECT
                    D->>CM: read()
                    CM->>J: Add(READ_ATTRIBUTES, tape = drive id), queued
                    Note over CM,J: queued under the drive, but not one of its steps:<br>state says IDLE while Occupied() is true
                end
            end
            D->>D: tape: refresh() again
            D->>TP: _asdict()
            TP->>CM: _asdict(): app_name, version, fingerprint, error
            opt a chip step is pending
                CM->>J: Get(entry), once per field
            end
            D-->>H: environment, drive_info, state, error, blocksize, reservation, tape, command
            Note over H,D: an exception here: the drive stays in the answer with its path and the error
        end
        H-->>T: 200 timestamp, tape_drive
    end
    T-->>C: answer
    T->>L: REST GET status elapsed_ms (DEBUG)
```

## `POST /host/drives/{drive}/rewind`

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Objects
        participant D as TapeDrive
        participant TP as Tape
        participant CM as CartridgeMemory
    end
    box rgba(128,128,128,0.08) Execution
        participant J as Job
        participant S as JobScheduler
        participant IO as TD_Ioctl
        participant L as Log
    end
    box rgba(128,128,128,0.08) Kernel
        participant K as st driver and drive
    end
    C->>T: POST /host/drives/{drive}/rewind
    T->>H: rewind(drive)
    H->>H: _drive(drive): _seen()
    opt no snapshot yet
        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
    end
    alt no drive at this index, or it is gone
        H-->>T: 404 No such drive (kept)
    else
        rect rgba(255,165,0,0.18)
            Note over H,J: Job.lock: nothing is queued for the drive between the look and the step
            H->>J: Occupied(drive id)
            alt the drive has orders
                J-->>H: true, the drive is not asked
            else idle
                H->>D: refresh()
                D->>J: Get(entry), for each of its steps
                H->>D: refreshTape(reread=False)
                D->>J: Occupied(drive id)
                D->>IO: ask status()
                IO->>K: MTIOCGET
                IO-->>D: no tape, online, write protect, density
                opt not online and a cartridge is in
                    D->>IO: ask ready()
                    IO->>K: TEST UNIT READY
                    IO-->>D: sense
                end
                opt the tape differs (state, type, write protect)
                    D->>TP: Tape.of(status, sense)
                    D->>L: TAPE CHANGE (INFO)
                    opt ONLINE or WRITE_PROTECT
                        D->>CM: read()
                        CM->>J: Add(READ_ATTRIBUTES), queued before the rewind
                    end
                end
                H->>D: tape.state
                D->>D: refresh() again
                D-->>H: E_Tape
                alt NO_TAPE, UNLOADED or NOT_READY
                    H->>H: refusal: no tape, not loaded, loading or unloading
                else ONLINE, WRITE_PROTECT or UNKNOWN
                    H->>D: Rewind()
                    D->>J: Add(CallCommand(TD_Ioctl.rewind), tape = drive id, deadline 600 s)
                    D->>D: entries += REWIND
                    D->>L: TAPE REWIND QUEUED (INFO)
                end
            end
        end
        alt refused
            H-->>T: 409 Rewind refused: reason (kept)
        else
            H-->>T: 202 Rewind queued (kept)
        end
    end
    T-->>C: answer
    T->>L: REST POST status elapsed_ms (INFO)
    rect rgba(100,149,237,0.15)
        Note over S,K: later: the scheduler thread, every 500 ms Job.Refresh() under Job.lock
        S->>J: _startEntries(): the oldest unfinished entry of the drive
        J->>IO: rewind(nst), in a CallCommand thread
        J->>L: JOB REWIND START (INFO)
        IO->>K: open O_NONBLOCK, MTIOCTOP MTREW, MTSETBLK 0, close
        Note over IO,K: up to about 90 s, cannot be interrupted
        opt EIO
            IO->>K: TEST UNIT READY, MTIOCGET: why not ready
        end
        IO-->>J: exit code 0, NO_MEDIUM, BUSY, NOT_READY, UNLOADED or 1
        S->>J: _updateStates(): COMPLETED, FAILED, or KILLED after 600 s
        J->>L: JOB REWIND END (INFO, ERROR if failed, WARNING if killed)
    end
    rect rgba(100,149,237,0.15)
        Note over H,J: later: whoever looks first (GET /host/drives/{drive}, the heartbeat, the next step)
        H->>D: refresh()
        D->>J: Get(entry)
        alt COMPLETED
            D->>TP: rewound(): at its begin, ONLINE
            D->>L: TAPE REWIND COMPLETED (DEBUG)
        else FAILED or KILLED
            D->>D: state NO_TAPE, BUSY, NOT_READY, UNLOADED or ERROR
            D->>L: TAPE REWIND FAILED (ERROR)
            opt NO_TAPE
                D->>TP: a new Tape: no tape
            end
        end
    end
```

## `POST /host/drives/{drive}/eject`

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Objects
        participant D as TapeDrive
        participant TP as Tape
        participant CM as CartridgeMemory
    end
    box rgba(128,128,128,0.08) Execution
        participant J as Job
        participant S as JobScheduler
        participant IO as TD_Ioctl
        participant L as Log
    end
    box rgba(128,128,128,0.08) Kernel
        participant K as st driver and drive
    end
    C->>T: POST /host/drives/{drive}/eject
    T->>H: eject(drive)
    H->>H: _drive(drive): _seen()
    opt no snapshot yet
        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
    end
    alt no drive at this index, or it is gone
        H-->>T: 404 No such drive (kept)
    else
        rect rgba(255,165,0,0.18)
            H->>J: Occupied(drive id)
            alt the drive has orders
                J-->>H: true, the drive is not asked
            else idle
                H->>D: refresh()
                D->>J: Get(entry), for each of its steps
                H->>D: refreshTape(reread=False)
                D->>J: Occupied(drive id)
                D->>IO: ask status()
                IO->>K: MTIOCGET
                IO-->>D: no tape, online, write protect, density
                opt not online and a cartridge is in
                    D->>IO: ask ready()
                    IO->>K: TEST UNIT READY
                    IO-->>D: sense
                end
                opt the tape differs (state, type, write protect)
                    D->>TP: Tape.of(status, sense)
                    D->>L: TAPE CHANGE (INFO)
                    opt ONLINE or WRITE_PROTECT
                        D->>CM: read()
                        CM->>J: Add(READ_ATTRIBUTES), queued before the eject
                    end
                end
                H->>D: tape.state
                D->>D: refresh() again
                D-->>H: E_Tape
                alt NO_TAPE or NOT_READY
                    H->>H: refusal: no tape, loading or unloading
                else ONLINE, WRITE_PROTECT, UNLOADED or UNKNOWN
                    H->>D: Eject()
                    D->>J: Add(CallCommand(TD_Ioctl.eject), tape = drive id, deadline 600 s)
                    D->>D: entries += EJECT
                    D->>L: TAPE EJECT QUEUED (INFO)
                end
            end
        end
        alt refused
            H-->>T: 409 Eject refused: reason (kept)
        else
            H-->>T: 202 Eject queued (kept)
        end
    end
    T-->>C: answer
    T->>L: REST POST status elapsed_ms (INFO)
    rect rgba(100,149,237,0.15)
        Note over S,K: later: the scheduler thread, every 500 ms Job.Refresh() under Job.lock
        S->>J: _startEntries(): the oldest unfinished entry of the drive
        J->>IO: eject(nst), in a CallCommand thread
        J->>L: JOB EJECT START (INFO)
        IO->>K: open O_NONBLOCK, MTIOCTOP MTOFFL (rewind and unload), close
        Note over IO,K: up to about 20 s, cannot be interrupted
        IO-->>J: exit code 0, NO_MEDIUM, BUSY or 1
        S->>J: _updateStates(): COMPLETED, FAILED, or KILLED after 600 s
        J->>L: JOB EJECT END (INFO, ERROR if failed, WARNING if killed)
    end
    rect rgba(100,149,237,0.15)
        Note over H,J: later: whoever looks first (GET /host/drives/{drive}, the heartbeat, the next step)
        H->>D: refresh()
        D->>J: Get(entry)
        alt COMPLETED
            D->>L: TAPE EJECT COMPLETED (INFO)
            D->>TP: a new Tape: no tape
            Note over H,TP: the next ask of the heartbeat finds the cartridge UNLOADED until it is taken out
        else FAILED or KILLED
            D->>D: state NO_TAPE, BUSY or ERROR
            D->>L: TAPE EJECT FAILED (ERROR)
            opt NO_TAPE
                D->>TP: a new Tape: no tape
            end
        end
    end
```

## `POST /host/drives/{drive}/load`

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Objects
        participant D as TapeDrive
        participant TP as Tape
        participant CM as CartridgeMemory
    end
    box rgba(128,128,128,0.08) Execution
        participant J as Job
        participant S as JobScheduler
        participant IO as TD_Ioctl
        participant L as Log
    end
    box rgba(128,128,128,0.08) Kernel
        participant K as st driver and drive
    end
    C->>T: POST /host/drives/{drive}/load
    T->>H: load(drive)
    H->>H: _drive(drive): _seen()
    opt no snapshot yet
        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
    end
    alt no drive at this index, or it is gone
        H-->>T: 404 No such drive (kept)
    else
        rect rgba(255,165,0,0.18)
            H->>J: Occupied(drive id)
            alt the drive has orders
                J-->>H: true, the drive is not asked
            else idle
                H->>D: refresh()
                D->>J: Get(entry), for each of its steps
                H->>D: refreshTape(reread=False)
                D->>J: Occupied(drive id)
                D->>IO: ask status()
                IO->>K: MTIOCGET
                IO-->>D: no tape, online, write protect, density
                opt not online and a cartridge is in
                    D->>IO: ask ready()
                    IO->>K: TEST UNIT READY
                    IO-->>D: sense
                end
                opt the tape differs (state, type, write protect)
                    D->>TP: Tape.of(status, sense)
                    D->>L: TAPE CHANGE (INFO)
                    opt ONLINE or WRITE_PROTECT
                        D->>CM: read()
                        CM->>J: Add(READ_ATTRIBUTES), queued
                    end
                end
                H->>D: tape.state
                D->>D: refresh() again
                D-->>H: E_Tape
                alt ONLINE, WRITE_PROTECT, NO_TAPE or NOT_READY
                    H->>H: refusal: a tape is loaded, no cartridge, loading or unloading
                else UNLOADED or UNKNOWN
                    H->>D: Load()
                    D->>J: Add(CallCommand(TD_Ioctl.load), tape = drive id, deadline 300 s)
                    D->>D: entries += LOAD
                    D->>L: TAPE LOAD QUEUED (INFO)
                end
            end
        end
        alt refused
            H-->>T: 409 Load refused: reason (kept)
        else
            H-->>T: 202 Load queued (kept)
        end
    end
    T-->>C: answer
    T->>L: REST POST status elapsed_ms (INFO)
    rect rgba(100,149,237,0.15)
        Note over S,K: later: the scheduler thread, every 500 ms Job.Refresh() under Job.lock
        S->>J: _startEntries(): the oldest unfinished entry of the drive
        J->>IO: load(nst), in a CallCommand thread
        J->>L: JOB LOAD START (INFO)
        IO->>K: open O_NONBLOCK, MTIOCTOP MTLOAD, close
        Note over IO,K: up to about 15 s, cannot be interrupted
        IO-->>J: exit code 0, NO_MEDIUM, BUSY or 1
        S->>J: _updateStates(): COMPLETED, FAILED, or KILLED after 300 s
        J->>L: JOB LOAD END (INFO, ERROR if failed, WARNING if killed)
    end
    rect rgba(100,149,237,0.15)
        Note over H,K: later: whoever looks first (GET /host/drives/{drive}, the heartbeat, the next step)
        H->>D: refresh()
        D->>J: Get(entry)
        alt COMPLETED
            D->>L: TAPE LOAD COMPLETED (INFO)
            D->>TP: loaded(): ONLINE, not known to be at its begin
            D->>D: _gather: ask the tape once the drive is idle
            opt the drive is idle
                D->>D: refreshTape()
                D->>IO: ask status(), maybe ready()
                IO->>K: MTIOCGET, TEST UNIT READY
                D->>TP: Tape.of(status, sense), loaded()
                opt ONLINE or WRITE_PROTECT
                    D->>CM: read()
                    CM->>J: Add(READ_ATTRIBUTES), queued
                end
            end
        else FAILED or KILLED
            D->>D: state NO_TAPE, BUSY or ERROR
            D->>L: TAPE LOAD FAILED (ERROR)
            opt NO_TAPE
                D->>TP: a new Tape: no tape
            end
        end
    end
```

## `POST /host/drives/{drive}/release`, `reserve`

One method, `reservation(drive, reserve)`.

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Objects
        participant D as TapeDrive
    end
    box rgba(128,128,128,0.08) Execution
        participant J as Job
        participant IO as TD_Ioctl
        participant L as Log
    end
    box rgba(128,128,128,0.08) Kernel
        participant K as st driver and drive
    end
    C->>T: POST /host/drives/{drive}/release or reserve
    T->>H: reservation(drive, reserve)
    H->>H: _drive(drive): _seen()
    opt no snapshot yet
        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
    end
    alt no drive at this index, or it is gone
        H-->>T: 404 No such drive (kept)
    else
        rect rgba(255,165,0,0.18)
            Note over H,J: Job.lock: the scheduler starts no dd while the drive is asked
            H->>J: Occupied(drive id)
            alt the drive has orders
                J-->>H: true, the drive is not asked
            else idle
                alt reserve
                    H->>D: reserve(): released = false
                    D->>IO: ask reserve()
                    IO->>K: PR OUT REGISTER AND IGNORE (key of the host), PR OUT RESERVE exclusive
                else release
                    H->>D: release(): released = true, also if it fails
                    D->>IO: ask release()
                    IO->>K: PR OUT RELEASE, PR OUT REGISTER AND IGNORE (key 0)
                end
                IO-->>D: done, or RESERVED (somebody else holds it), or no answer within 2 s
                D->>IO: ask reservation()
                IO->>K: PR IN READ KEYS, READ RESERVATION
                IO-->>D: keys, holder, mine
                D->>L: TAPE RESERVE or RELEASE COMPLETED (INFO), REFUSED (WARNING)
                D-->>H: done
                opt not done
                    H->>H: refusal = drive.error
                end
            end
        end
        alt refused
            H-->>T: 409 Reserve or Release refused: reason (kept)
        else
            H-->>T: 200 Drive reserved or released (kept)
        end
    end
    T-->>C: answer
    T->>L: REST POST status elapsed_ms (INFO)
    Note over H,K: a released drive is not reserved again by the heartbeat, but still asked every 30 s
```

## The planned paths of a drive

`POST /host/drives/{drive}/toc`, `write`, `restore`, `format`, `benchmark`, `cancel`, `abort` and
`GET /host/drives/{drive}/job`. One method, `planned(drive, name)`; the body of a request is not read.

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Execution
        participant L as Log
    end
    C->>T: POST /host/drives/{drive}/toc, write, restore, format, benchmark, cancel, abort, GET .../job
    T->>H: planned(drive, name)
    H->>H: _drive(drive): _seen()
    opt no snapshot yet
        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
    end
    alt no drive at this index, or it is gone
        H-->>T: 404 No such drive (kept)
    else
        H-->>T: 501 Not built yet: name (kept)
    end
    T-->>C: answer
    T->>L: REST status elapsed_ms (ERROR for the 501, it counts as a server error)
```

## `GET /host/mounts`

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Execution
        participant L as Log
    end
    C->>T: GET /host/mounts
    T->>H: mounts()
    H->>H: _seen()
    opt no snapshot yet
        H->>H: wait for the first beat, or make it here (_look(), the heartbeat)
    end
    H-->>T: 200 timestamp, mounts (kept)
    T-->>C: answer
    T->>L: REST GET /host/mounts 200 elapsed_ms (DEBUG)
```

## `GET /host/jobs`

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Execution
        participant J as Job
        participant L as Log
    end
    C->>T: GET /host/jobs
    T->>H: jobs()
    rect rgba(255,165,0,0.18)
        H->>J: Lists()
        loop each urgent entry
            J->>J: _checkUrgent(): take over a finished ask, give up one past its deadline
            opt it finished or was given up
                J->>L: JOB END (DEBUG)
            end
        end
        J->>J: queue and urgent entries by caller, state per caller: RUNNING, else FAILED, else COMPLETED
        J-->>H: caller, state, entries with their commands
    end
    H-->>T: 200 JSON
    T-->>C: answer
    T->>L: REST GET /host/jobs 200 elapsed_ms (DEBUG)
```

## `GET /host/errors`

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Execution
        participant J as Job
        participant EA as ErrorArchive
        participant L as Log
    end
    C->>T: GET /host/errors
    T->>H: errors()
    rect rgba(255,165,0,0.18)
        H->>J: Errors()
        loop each urgent entry
            J->>J: _checkUrgent(): take over a finished ask, give up one past its deadline
        end
        J->>J: _archiveFailed(): lists whose entries have all finished and one failed, once each
        loop each new failed list
            J->>EA: add(caller, entries, failed)
            EA->>EA: the same failure of the same caller counts up, at most 200
        end
        J->>EA: list()
        EA-->>J: id, caller, count, first, last, errors, entries
        J-->>H: the errors, the latest at the end
    end
    H-->>T: 200 JSON
    T-->>C: answer
    T->>L: REST GET /host/errors 200 elapsed_ms (DEBUG)
```

## `DELETE /host/errors`

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Execution
        participant J as Job
        participant EA as ErrorArchive
        participant L as Log
    end
    C->>T: DELETE /host/errors
    T->>H: deleteErrors()
    rect rgba(255,165,0,0.18)
        H->>J: Forget()
        J->>EA: clear()
        EA-->>J: how many
        J-->>H: count
    end
    H->>L: REST DELETE_ERRORS, count (INFO)
    H-->>T: 200 count errors deleted (kept)
    T-->>C: answer
    T->>L: REST DELETE /host/errors 200 elapsed_ms (INFO)
```

## `DELETE /host/errors/{error_id}`

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Execution
        participant J as Job
        participant EA as ErrorArchive
        participant L as Log
    end
    C->>T: DELETE /host/errors/{error_id}
    T->>H: deleteError(error_id)
    rect rgba(255,165,0,0.18)
        H->>J: Forget(error_id)
        J->>EA: delete(error_id)
        EA-->>J: found or not
        J-->>H: 1 or 0
    end
    alt not found
        H-->>T: 404 No such error (kept)
    else
        H->>L: REST DELETE_ERROR error_id (INFO)
        H-->>T: 200 Error deleted (kept)
    end
    T-->>C: answer
    T->>L: REST DELETE status elapsed_ms (INFO)
```

## `GET /host/version`

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Execution
        participant L as Log
    end
    C->>T: GET /host/version
    T->>H: version()
    H->>H: Version._asdict(): name, version, word
    H-->>T: 200 JSON (kept)
    T-->>C: answer
    T->>L: REST GET /host/version 200 elapsed_ms (DEBUG)
```

## `GET /host/log`

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    box rgba(128,128,128,0.08) Entry point
        participant T as tbkd.py
    end
    box rgba(128,128,128,0.08) Requests
        participant H as Host
    end
    box rgba(128,128,128,0.08) Execution
        participant L as Log
    end
    C->>T: GET /host/log?after=n
    T->>H: log(after, 0 if not given)
    alt after is no number
        H-->>T: 400 after is no number
    else
        H->>L: entries(n)
        L-->>H: the kept entries numbered above n, the oldest first, at most 10000
        H-->>T: 200 JSON
    end
    T-->>C: answer
    T->>L: REST GET /host/log status elapsed_ms (DEBUG)
```

Not drawn: the start and the stop of tbkd ([tbkd](tbkd.md), [Host](backend/Host.md)).
