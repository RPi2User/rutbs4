# FormatJob

`backend/FormatJob.py`: the format of a tape, a `BLANK` TOC at its begin, queued as one run list.

## Purpose

Only a formatted tape is written: the leading TOC decides whether a tape is used ([Fingerprint](Fingerprint.md)). A
format gives the tape that TOC and so its fingerprint, and ends whatever was on it. tbkd answers the REST path at once
([Host](Host.md) `format`), so the format must not wait for the drive. `FormatJob` queues it and returns.

```
rewind → BLANK TOC → rewind → check [→ write the fingerprint into an empty chip]
```

## Design

- **Queued and answered at once.** `queue()` asks the drive whether there is a usable tape (`requireTape()`, which
  also queues the read of the chip) and refuses a write protected one; everything else is decided by the steps.
- **The fingerprint is decided when the drive gets to the TOC**, in the `prepare` of its write (as
  [WriteJob](WriteJob.md) seals its leading TOC). By then the chip is read: the drive runs its entries strictly in
  queue order. The TOC gets the fingerprint of the chip if it carries one, else a new one. A chip that holds what is
  no fingerprint keeps it; the TOC gets a new one, and `messages` and the log say so.
- **An empty chip gets the fingerprint after the TOC**, so it is only written when the TOC is on the tape. The closing
  check queues that write (`CartridgeMemory.format(fingerprint=...)`), as part of the job: the job is `RUNNING` until
  it is done. A chip that refuses it, or does not keep it, is a message; the format is `COMPLETED` all the same. A
  chip that holds anything is never written.
- **A list of its drive** (`Job.DriveCaller()`), as the look at a tape: the drives format side by side, and a format
  waits for no job of the host. A look of the same drive that still runs is `JobBusy`.
- **The job keeps its entries** and what it found, so `state` and `_asdict()` stay when the next job of the drive
  makes the registry forget them.
- **It asks for nothing.** Whoever queues a format has decided; the operator is asked by the client, if at all.
- **A request ends it** (`cancel(abort)`, [Job](Job.md) `Cancel()`): a cancel still rewinds and checks, the chip gets
  nothing; an abort only ends. Either way the tape needs a format.
- With a library, the `BLANK` TOC is kept there once it is on the tape (`leading`); a copy that cannot be kept is in
  the log and changes nothing.

## How it works

```python
job = FormatJob(drive, tocDir="/var/lib/tbkd/tocs")
job.queue()             # ValueError: no usable tape, write protected; JobBusy: a job of the drive runs
job.wait()              # also for the chip
job.state, job.fingerprint, job.header
```

```mermaid
stateDiagram-v2
    [*] --> NEW
    NEW --> RUNNING: queue()
    RUNNING --> COMPLETED: the BLANK TOC is on the tape and rewound, the chip is done
    RUNNING --> FAILED: a step failed, the reason in messages
    RUNNING --> CANCELLED: cancel(), rewound
    RUNNING --> ABORTED: cancel(abort=True)
```

The chip does not count for the state. `_asdict()`: `runlist`, `state`, `drive`, `fingerprint` and `header` (of the
`BLANK` TOC; empty until it is sealed), `messages` (what the chip said, and why the job failed), `steps` (the four
entries and the write of the chip, as `Entry._asdict()`).
[Fingerprint](Fingerprint.md) `format()` is the same job, waited for.

## TODO

- The block size benchmark as part of the format, its pick in the header of the `BLANK` TOC
  ([BlockSizeBenchmark](BlockSizeBenchmark.md)).

## Tests

[UT_FormatJob](../tests/UT_FormatJob.md); [UT_Fingerprint](../tests/UT_Fingerprint.md) through `format()`.
