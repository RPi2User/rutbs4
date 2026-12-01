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
  read cannot put corrupt data on the tape unnoticed. So the source must deliver about twice the tape rate. The
  thread limit (`--threads`) is how the operator fits the checksums to the source (one disk, a RAID, a SAN); more
  threads than the source can serve take bandwidth from the tape stream.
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

50 GiB in 18 files, page cache emptied before each run ([research/concurrency.md](../research/concurrency.md)):

| Drive and source | Threads | Write | Drive waits for file 1 | Gaps |
|------------------|---------|-------|------------------------|------|
| LTO-8, RAID 0 of 4 HDDs | 2 | 7:09 | 47 s | none |
| LTO-8, RAID 0 of 4 HDDs | 4 | 8:18 | 47 s | none, but the tape slows from 245 to 146 MB/s |
| LTO-3, one HDD | 2 | 19:01 | 176 s | three, 142 s in total |

## TODO

- A REST path for the write; `JobBusy` becomes 409.
- Invalidate the tape when it is full (see [TapeDrive](TapeDrive.md)).
- Optional read-back verification after a write.
- Measure with a large live VM disk (about 1 TiB) as source; its checksum changes while it is read, so only the
  speed can be measured with it.

## Tests

[UT_WriteJob](../tests/UT_WriteJob.md); on the real drive through [UT_ReadJob](../tests/UT_ReadJob.md) (`E`).
