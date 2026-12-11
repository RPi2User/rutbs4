# ReadJob

`backend/ReadJob.py`: the restore of a whole tape into a directory.

## Purpose

A restore must show the operator which tape is loaded before it asks for the passphrase, restore every file with its
relative path, check every checksum, and in the end say whether the result can be trusted. `ReadJob` does that in two
steps.

```
look():   rewind → read the leading TOC → rewind → check                          (no passphrase; open() waits for it)
queue():  rewind → leading TOC → same tape? → per file: read, decrypt, checksum in one pipe → trailing TOC → check → compare → rewind
```

## Design

- **From the begin to the end, nothing skipped or seeked.** The leading TOC says how many files follow, so nothing is
  read behind the trailing TOC (a read at the end of the data latches the `st` driver).
- **The look is queued and answered at once** (`look()`, the REST path `toc`): a closing check runs when the look is
  over, however it went, and keeps the leading TOC and its `header`, or the reason in `messages`. `open()` is the
  look waited for (the command line programs, [Fingerprint](Fingerprint.md)).
- **The leading TOC must be read cleanly**, or the tape is not used: the job is `FAILED` with the reason (`open()`
  raises `RuntimeError` with it). That is no failure of a step, so it is not in the error archive; the tape needs a
  format. A first block larger than a TOC block makes `dd` say "Cannot allocate memory"; the reason then says what
  that means: the tape file is no TOC (a block size benchmark leaves such a tape). A cartridge memory with another
  fingerprint is reported in `messages` and the log, and stops nothing.
- **The look says which tape it was**: `fingerprint` (that of the chip if it has one, else of the leading TOC, as
  [Fingerprint](Fingerprint.md) `of()` decides) and `tape`, the object the drive described. The drive replaces that
  object when it finds another tape (eject, load, a change the heartbeat sees), so a write after the look can tell
  that the tape is still the one looked at ([Host](Host.md)). A tape swapped between two beats that looks the same
  is not seen there: the restore reads the leading TOC again and checks it is the one the look read
  (`otherTape()`) before the first file. On another tape it ends politely (`JobStop`): it reads nothing, removes the
  target files it made, is `REFUSED` with the reason (a WARNING in the log), rewinds, and the drive is asked again
  what tape it is (`recheck()`), so the heartbeat looks at the new one. A write does the same ([WriteJob](WriteJob.md)).
- **The job keeps its entries** and what it found, so `state` and `_asdict()` do not depend on the registry: the next
  look of the drive forgets the entries of this one, `GET /host/drives/<drive>/job` still shows it. The files of a
  restore keep theirs as well ([File](File.md)).
- **The trailing TOC decides.** It must be a TOC, open with the same passphrase, describe the same plan
  (`TableOfContent.differences()`) and say `COMPLETE`. Otherwise the job is `FAILED`: "The tape is not valid", and
  "The files in the target must not be trusted", whatever the files look like. There is no fallback to a copy in the
  library.
- **The checksum is made while the tape is read** (`dd | openssl -d | tee <file> | openssl sha256 -r`) and compared
  after the trailing TOC has delivered the values. Every file is read once, and the restore is one stream: the thread
  limit takes no part in it. The target must write at the tape rate.
- **Refused up front**, before anything is created: a wrong passphrase (`TOC_WrongPassphrase`, the operator may try
  again), a leading TOC that says `FAILED`, `CANCELLED` or `BLANK`, a write the TOC library of this host knows did not end or
  failed (`TableOfContent.stopped()`: its leading TOC is kept, its trailing one is not or says `FAILED`; the look
  says so in `messages` and stays `OPEN` for a write), an invalid block size in the header, a key that is not hex, a
  file that already exists in the target, a target mount that is too small. `File.Restore()` keeps every path inside
  the target directory. `queue()` then makes the target files empty; if one cannot be made, or another job of the
  tape runs (`JobBusy`), those made are removed again.
- **The passphrase is held only until the trailing TOC is checked** or the job closes.
- The look at a tape is a list of its drive (`Job.DriveCaller()`: the fingerprint is not known yet, and the drives
  look side by side); the restore belongs to the fingerprint of the tape. The heartbeat of tbkd looks at every new
  tape by itself ([Host](Host.md)). The target is needed by `queue()` only; without one it refuses.
- **A request ends the job** (`cancel(abort)`, [Job](Job.md) `Cancel()`). A cancel keeps the closing steps: the
  rewind, and the check of a look or the close of a restore. The close removes every file that was not read to its
  end (the one in the pipe, and those made empty by `queue()`); the files read are kept and reported `UNCHECKED`: their
  checksums are in the trailing TOC, which was not read. An abort keeps nothing and leaves the target as it is; it
  also ends a cancel that hangs.
- With a library, both TOCs are kept opened after a good restore (`leading.plain`, `trailing.plain`, mode 0600).
  **They contain every key.** A copy that cannot be kept is a message; the restore is still good.

## How it works

```python
job = ReadJob(drive, "/data/restore", tocDir="/var/lib/tbkd/tocs")
header = job.open()          # fingerprint, created, hostname, body_cipher, ...
job.queue("passphrase")      # TOC_WrongPassphrase: nothing was queued, ask again
job.wait()                   # job.state: NEW, OPEN, RUNNING, COMPLETED, FAILED, REFUSED
```

Without waiting, as tbkd does: `look = ReadJob(drive, tocDir=...)`, `look.look()` returns the entry ids at once.
A restore starts from a look that is done: `job = ReadJob.after(look, "/data/restore")`, then `job.queue(passphrase)`.
It reads nothing of the look again, and the look stays `OPEN` for the next request ([Host](Host.md)).
`queue(passphrase, validate=False)` compares no file with its checksum: each file is read as if the tape had none, the
job says so in `messages` (`ReadJob.UNCHECKED`) and `validate`. A request may ask for it; the trailing TOC still decides.

```mermaid
stateDiagram-v2
    [*] --> NEW
    NEW --> RUNNING: look()
    RUNNING --> OPEN: the leading TOC is read, header
    RUNNING --> FAILED: no leading TOC, the reason in messages
    OPEN --> RUNNING: queue(passphrase), with a target
    RUNNING --> COMPLETED: every entry completed, every checksum matched
    RUNNING --> FAILED: a step failed, or the trailing TOC says no
    RUNNING --> REFUSED: the leading TOC is another one than the look read, nothing is read
    RUNNING --> CANCELLED: cancel(), the closing steps are done
    RUNNING --> ABORTED: cancel(abort=True)
```

`COMPLETED` means every entry completed and every file is `IDLE` (checksum matched, unless `validate` was false);
`MISMATCH` marks a file whose checksum differs, `UNCHECKED` one a cancel kept, `REMOVED` one it removed. `_asdict()`: `runlist` (of the look until a restore is queued),
`state`, `drive`, `target`, `validate`, `header` (of the leading TOC, `{}` before), `messages`, `files` (id, path,
state, messages), `steps` (the entries of the look, then those of the restore, as `Entry._asdict()`).

## Research results

28 GiB in 5 files are read without a gap, the checksum in the same pipe; 2 and 4 threads give the same duration.
[research/concurrency.md](../research/concurrency.md).

## TODO

- Restore modification time and permissions (not in the TOC yet), and a single file.
- A tape written by another host, whose write was stopped, is read until its data ends: the restore fails there, with
  how far the file came ("Reading ... stopped after n of size bytes"). Only a seek to the trailing TOC would tell
  before, and nothing is seeked.
- `look()` reads the chip again (`requireTape()` reads the tape anew), although the heartbeat has just read it.

## Tests

[UT_ReadJob](../tests/UT_ReadJob.md), including the round trip on the real drive.
