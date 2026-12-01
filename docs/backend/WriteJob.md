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
  An earlier design wrote every checksum into the leading TOC, so the drive idled through the whole checksum phase:
  214 GB in 227 files took 44 min on the LTO-8, of which the tape needs about 16.
- **Every source byte is read twice, on purpose**: once for the checksum, at full speed, and once into the tape pipe.
  A source that cannot sustain that fails before the long run on the tape, and a link that fails under the first
  read cannot put corrupt data on the tape unnoticed. The thread limit (`--threads`) is how the operator fits the
  checksums to the source (one disk, a RAID, a SAN) and leaves the tape stream its bandwidth.
- **Each TOC is sealed right before its `dd` starts** (`prepare` hook) and fed as its standard input; no TOC is
  written to disk. The trailing TOC is `COMPLETE`, or `FAILED` if any step of the runlist failed.
- **After a failure** no further file is written; the trailing TOC and the rewind still run (closing steps), the
  eject does not. If the leading TOC never reached the tape, the trailing one is not written either: the tape was not
  touched.
- **A tape is only written if its leading TOC was read cleanly** (`Fingerprint.of()`), and the TOCs carry the
  fingerprint of the chip if it has one, else that of the leading TOC. A write never makes a fingerprint; a tape
  without a readable TOC needs a format ([Fingerprint](Fingerprint.md)).
- **No overwrite protection.** A write starts at the begin of the tape, whatever it holds. An important tape gets its
  write protect switch set.
- **A tape job belongs to the fingerprint of its tape** (`Job.NewList()`): a second job of the same tape is refused
  with `JobBusy` while the first runs.
- **Encryption is the default.** Without a passphrase the request is refused ("Passphrase for encryption required")
  unless `unencrypted=True`; then the TOC removes all encryption and a passphrase is refused as well.
- **Nothing is spread over tapes.** The files must fit the native capacity of the tape, if that is known.
- **The TOC library** gets each TOC once it is on the tape, exactly those bytes (`then` hook). A copy that cannot be
  kept is a message and an ERROR in the log; it never fails the job.

## How it works

```python
job = WriteJob("/data/in", drive, "passphrase", tocDir="/var/lib/tbkd/tocs")   # scans the folder, makes the keys
job.queue()        # checks, reads the leading TOC, queues everything; ValueError or JobBusy if refused
job.wait()         # or poll job.state: NEW, RUNNING, COMPLETED, FAILED
print(job)         # state, fingerprint, messages, per file id, path and state
```

`WriteJob(inputDir, tapeDrive, passphrase, tocDir="", checksum=SHA256, encryption=AES256CBC, eject=False, unencrypted=False)`.
`queue()` refuses: no files, no usable tape, write protected, the files do not fit, no leading TOC.

## Research results

A write of 18 files, 50 GiB, on the LTO-3 with 2 threads and one HDD as source took 16 min 32 s. The drive waited
2 min 12 s for the checksum of the first (largest) file and was never idle afterwards; the 20 GiB file went at
79.7 MB/s, the native rate. Chart: [research/concurrency-lto3.md](../research/concurrency-lto3.md).

## TODO

- A REST path for the write; `JobBusy` becomes 409.
- Invalidate the tape when it is full (see [TapeDrive](TapeDrive.md)).
- Optional read-back verification after a write.
- Measure on the LTO-8 how much of the former idle time is gone, and whether
  `dd | openssl -d | tee | openssl sha256` keeps up with its rate on a restore. A large live VM disk (about 1 TiB)
  is the planned source; its checksum changes while it is read, so only the speed can be measured with it.

## Tests

[UT_WriteJob](../tests/UT_WriteJob.md); on the real drive through [UT_ReadJob](../tests/UT_ReadJob.md) (`E`).
