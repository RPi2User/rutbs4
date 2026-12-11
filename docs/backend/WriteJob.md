# WriteJob

`backend/WriteJob.py`: one write request, a directory onto a tape, queued as one run list.

## Purpose

A write is more than its files: the tape has to be identified, the leading TOC written before the first file, the
trailing TOC after the last one with the result of every step, and the tape rewound whatever happened. `WriteJob`
checks the request and queues all of it in one go.

```
rewind → leading TOC → per file, largest first: checksum, then encrypt + write in one pipe → trailing TOC → rewind [→ eject]
```

## Design

- **The order on tape is the order of the queue**, fixed before anything runs (see [Job](Job.md), [Folder](Folder.md)).
- **The tape starts with the first file.** The leading TOC waits for no checksum: it holds the plan and the keys
  (state `IDLE`). A write waits only for the checksum of its own file. The checksums go into the trailing TOC.
- **Every source byte is read twice, on purpose**: once for the checksum, at full speed, and once into the tape pipe.
  A source that cannot sustain that fails before the long run on the tape, and a link that fails under the first
  read cannot put corrupt data on the tape unnoticed. The thread limit (`--threads`) is how the operator fits the
  checksums to the source (one disk, a RAID, a SAN), so they leave the tape stream the bandwidth it needs.
- **Each TOC is sealed right before its `dd` starts** (`prepare` hook) and fed as its standard input; no TOC is
  written to disk. The trailing TOC is `COMPLETE`, or `FAILED` if any step of the runlist failed.
- **After a failure** no further file is written; the trailing TOC and the rewind still run (closing steps), the
  eject does not. If the leading TOC never reached the tape, the trailing one is not written either: the tape was not
  touched.
- **A request ends the job** (`cancel(abort)`, [Job](Job.md) `Cancel()`). Every step ends, the closing ones too.
  Once the tape was written (the leading TOC has started), a cancel then rewinds, writes a `CANCELLED` TOC without files
  at its begin and rewinds again: it hides every file behind it, a restore is refused, the tape keeps its identity
  and takes the next write. Before that the tape is as it was. An abort only ends: the leading TOC still holds the
  plan, the trailing one is missing, the tape is not valid until it is written again or formatted. An abort also ends
  a cancel that hangs; a cancel that could not write its TOC leaves the job `FAILED`.
- **A tape is only written if its leading TOC was read cleanly** (`Fingerprint.of()`), and the TOCs carry the
  fingerprint of the chip if it has one, else that of the leading TOC. A write never makes a fingerprint; a tape
  without a readable TOC needs a format ([Fingerprint](Fingerprint.md)).
- **No overwrite protection.** A write starts at the begin of the tape, whatever it holds. An important tape gets its
  write protect switch set.
- **A tape job belongs to the fingerprint of its tape** (`Job.NewList()`): a second job of the same tape is refused
  with `JobBusy` while the first runs.
- **The job keeps its entries**, and so do its files ([File](File.md)): `state` and `_asdict()` do not depend on the
  registry, which recycles them with the next job of the tape. `_asdict()` shows them all in `steps`, as
  `Entry._asdict()`: what a step waits for (`depends_on`, `wait_for`) is in the same list, with its progress. A tape
  job seldom has more than about 1000 files (small files make the drive shoe-shine), so that is a few thousand entries.
- **No encryption needs saying so.** Without a passphrase the job is refused ("Passphrase for encryption required")
  unless `unencrypted=True`; then the TOC removes all encryption and a passphrase is refused as well. The command
  line encrypts by default (`--encryption none` to skip it); the REST path writes unencrypted unless a passphrase is
  given and says so to the job ([Host](Host.md)).
- **Nothing is spread over tapes.** The files must fit the native capacity of the tape, if that is known.
- **The TOC library** gets each TOC once it is on the tape, exactly those bytes (`then` hook). A copy that cannot be
  kept is a message and an ERROR in the log; it never fails the job.

## How it works

```python
job = WriteJob("/data/in", drive, "passphrase", tocDir="/var/lib/tbkd/tocs")   # scans the folder, makes the keys
job.queue()        # checks, reads the leading TOC, queues everything; ValueError or JobBusy if refused
job.wait()         # or poll job.state: NEW, RUNNING, COMPLETED, FAILED, REFUSED, CANCELLED, ABORTED
print(job)         # state, source, encryption, checksum, fingerprint, messages, per file id, path and state, steps
```

`WriteJob(inputDir, tapeDrive, passphrase, tocDir="", checksum=SHA256, encryption=AES256CBC, eject=False, unencrypted=False)`.
`queue()` refuses: no files, no usable tape, write protected, the files do not fit, no leading TOC.
`cancel(abort=False)` ends a job that runs, else `ValueError`; `messages` says what became of the tape.
`queue(fingerprint, seen)` takes the fingerprint of a look that is done ([ReadJob](ReadJob.md) `look()`, the REST
path `toc`) and waits for nothing: tbkd answers a request at once ([Host](Host.md)). With `seen`, the header of the
leading TOC that look read, the job reads that TOC again before it writes (rewind, read, rewind, a CHECK). On a tape
swapped since the look it ends politely (`JobStop`): nothing is written, the job is `REFUSED` and says why, a WARNING
in the log, the tape is rewound, and the drive is asked again what tape it is (`recheck()`), so the heartbeat looks
at the new one.

## Research results

28 GiB in 5 files ([research/concurrency.md](../research/concurrency.md)): the drive starts once the checksum of the
largest file is done (55 s on the LTO-3, 34 s on the LTO-8) and then writes without a gap. 2 and 4 threads give the
same duration; only the other checksums finish at a different time, long before the drive needs them.

## TODO

- Invalidate the tape when it is full (see [TapeDrive](TapeDrive.md)).
- Optional read-back verification after a write.
- Measure with a large live VM disk (about 1 TiB) as source; its checksum changes while it is read, so only the
  speed can be measured with it.

## Tests

[UT_WriteJob](../tests/UT_WriteJob.md); on the real drive through [UT_ReadJob](../tests/UT_ReadJob.md) (`E`).
