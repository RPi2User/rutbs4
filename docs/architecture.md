# Architecture

Four layers, each using only the ones below it:

| Layer | Modules | Role |
|-------|---------|------|
| Entry points | `tbkd.py`, `logd.py`, the command line programs | Parse a request, hand it to the backend, print or serve the answer |
| Requests | `Host`, `WriteJob`, `ReadJob`, `FormatJob`, `Fingerprint`, `BlockSizeBenchmark` | Check a request and queue its complete run list |
| Objects | `Folder`, `File`, `Checksum`, `Encryption`, `TableOfContent`, `TD_Pool`, `TapeDrive`, `Tape`, `TapeType`, `CartridgeMemory`, `Mount` | Know what a step means and build its `Command`; derive their state from the job entries |
| Execution | `Job`, `Command`, `CallCommand`, `TD_Ioctl`, `ErrorArchive`, `Log` | Start, schedule and observe processes and ioctl calls |

```mermaid
flowchart TB
    subgraph entry [Entry points]
        tbkd["tbkd.py"]
        cli["write_folder_to_tape.py<br/>read_tape_to_folder.py<br/>format_tape.py<br/>benchmark_tape.py"]
        logd["logd.py"]
    end
    subgraph requests [Requests]
        Host
        WriteJob
        ReadJob
        FormatJob
        Fingerprint
        BlockSizeBenchmark
    end
    subgraph objects [Objects]
        Folder --> File
        File --> Checksum
        File --> Encryption
        TableOfContent
        TD_Pool --> TapeDrive
        TapeDrive --> Tape
        Tape --> CartridgeMemory
        Mount
    end
    subgraph execution [Execution]
        Job --> Command
        CallCommand --> Command
        TD_Ioctl
        Log
    end
    tbkd --> Host
    cli --> WriteJob & ReadJob & Fingerprint & BlockSizeBenchmark
    logd --> Log
    Host --> TD_Pool
    WriteJob --> Folder & TableOfContent & Fingerprint
    ReadJob --> File & TableOfContent & Mount
    Fingerprint --> ReadJob & FormatJob
    FormatJob --> TableOfContent
    BlockSizeBenchmark --> TapeDrive
    objects --> Job
    TapeDrive --> TD_Ioctl
    CartridgeMemory --> TD_Ioctl
```

## Data path

What is written and how it is described. `File` is the core object: every phase of a file is one job entry.

```mermaid
classDiagram
    direction LR
    class WriteJob {
        +queue() list
        +wait(timeoutSec) bool
        +state str
        +messages list
    }
    class ReadJob {
        +open() dict
        +queue(passphrase) list
        +wait(timeoutSec) bool
        +state str
        +files list
    }
    class FormatJob {
        +queue() list
        +wait(timeoutSec) bool
        +state str
        +fingerprint str
        +messages list
    }
    class Fingerprint {
        <<static>>
        +of(drive) str
        +format(drive, tocDir) str
    }
    class TableOfContent {
        +seal(passphrase, checksums) str
        +removeEncryption()
        +keep(directory, text, kind)$ str
        +readHeader(text)$ dict
        +open(text, passphrase)$ dict
        +differences(first, last)$ list
    }
    class TOC_Header {
        +fingerprint str
        +state TOC_State
        +blocksize str
        +bodyCipher E_Mode
    }
    class Folder {
        +files list
        +queueWrite(drive, runlist) list
        +removeEncryption()
    }
    class File {
        +id int
        +size int
        +state FileState
        +Validate() str
        +Write(drive) str
        +Read(drive, target) str
        +Restore(entry, targetDir)$ File
    }
    class Checksum {
        +type ChecksumType
        +value str
        +state ChecksumState
    }
    class Encryption {
        +mode E_Mode
        +filter(decrypt) str
        +env dict
    }
    class Key {
        +value str
        +iv str
    }
    WriteJob --> Folder
    WriteJob --> TableOfContent
    WriteJob ..> Fingerprint : of()
    Fingerprint ..> ReadJob : open()
    Fingerprint ..> FormatJob : format()
    FormatJob ..> TableOfContent : BLANK TOC
    ReadJob --> "*" File : Restore()
    ReadJob ..> TableOfContent : open(), differences()
    TableOfContent --> Folder
    TableOfContent --> TOC_Header
    Folder "1" --> "*" File
    File --> FilePath
    File --> Checksum
    File --> Encryption
    Encryption --> Key
```

## Drives and execution

How a step reaches the drive. A `TapeDrive` step is a `Command` (a `dd` pipe) or a `CallCommand` (an ioctl of
`TD_Ioctl`), queued in `Job` under the id of the drive. The drive, the tape and the chip derive their state from the
entries of their steps; the drive keeps them until it has taken them over, and its state is everything the queue holds
for it.

```mermaid
classDiagram
    direction LR
    class TD_Pool {
        +drives list
        +messages list
        +scan() list
        +gatherDrives() list
    }
    class TapeDrive {
        +id str
        +state TD_State
        +tape Tape
        +Rewind() str
        +Eject() str
        +Load() str
        +Write(source) str
        +Read(target) str
        +WriteRandom(size, blocksize) str
        +poll()
        +reserve() bool
        +release() bool
        +requireTape()
    }
    class Tape {
        +state E_Tape
        +write_protect bool
        +begin_of_tape bool
        +of(status, sense)$ Tape
        +refusal() str
    }
    class TapeType {
        +type E_TapeType
        +native_capacity int
        +native_rate int
        +detect(density)$ TapeType
    }
    class CartridgeMemory {
        +fingerprint str
        +known bool
        +read() str
        +format(runlist, fingerprint) str
    }
    class TD_Ioctl {
        <<static>>
        +rewind(device)
        +eject(device)
        +load(device)
        +status(device) dict
        +serial(device) str
        +readAttributes(device) bytes
        +reserve(device)
    }
    class Job {
        <<static>>
        +Add(cmd) str
        +Run(cmd) Command
        +NewList(caller) str
        +Wait(ids) bool
        +Refresh()
        +Work()
        +Flush()
    }
    class Entry {
        +id str
        +state EntryState
        +tape str
        +runlist str
        +caller str
    }
    class Command {
        +cmd str
        +exitCode int
        +start()
        +kill()
        +status()
        +progress() float
    }
    class CallCommand {
        +result
    }
    TD_Pool "1" --> "*" TapeDrive
    TapeDrive --> Tape
    Tape --> TapeType
    Tape --> CartridgeMemory
    TapeDrive ..> TD_Ioctl : CallCommand
    CartridgeMemory ..> TD_Ioctl : CallCommand
    TapeDrive ..> Job : steps
    CartridgeMemory ..> Job : steps
    Job "1" --> "*" Entry
    Job --> ErrorArchive
    Job --> JobScheduler
    Entry --> Command
    CallCommand --|> Command
```

## Service

```mermaid
classDiagram
    direction LR
    class tbkd["tbkd.py"]
    tbkd : Flask routes
    tbkd : main()
    class Host {
        +start()
        +beat() dict
        +shutdown()
        +status() Response
        +drives() Response
        +jobs() Response
        +log(after) Response
    }
    class Response {
        +_asdict() dict
    }
    tbkd --> Host
    Host --> Response
    Host --> TD_Pool
    Host ..> Job : Lists(), Errors(), Recycle()
    Host ..> Mount : list()
    Host ..> Log : entries()
```

How drive and checksums overlap in time, and what the thread limit changes, is measured in
[research/concurrency.md](research/concurrency.md).

## A write, step by step

```mermaid
sequenceDiagram
    actor Operator
    participant CLI as write_folder_to_tape.py
    participant W as WriteJob
    participant FP as Fingerprint
    participant J as Job
    participant D as TapeDrive
    Operator->>CLI: --dir, passphrase
    CLI->>W: WriteJob(dir, drive, passphrase)
    Note over W: Folder scans the source, every File gets its size and key
    CLI->>W: queue()
    W->>FP: of(drive)
    FP->>J: rewind, read leading TOC, rewind (caller: host)
    FP-->>W: fingerprint, or ValueError: the tape needs a format
    W->>J: NewList(fingerprint)
    W->>J: rewind, first TOC, per file checksum and write, last TOC, rewind [, eject]
    loop every tick (500 ms)
        J->>D: start the oldest step of the drive
        J->>J: start checksums up to the thread limit
    end
    Note over J,D: prepare hooks seal each TOC right before its dd starts
    CLI->>W: wait()
    W-->>CLI: COMPLETED or FAILED, per file state
```
