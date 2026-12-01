# ReadJob

`backend/ReadJob.py`: the restore of a whole tape into a directory.

## Purpose

A restore must show the operator which tape is loaded before it asks for the passphrase, restore every file with its
relative path, check every checksum, and in the end say whether the result can be trusted. `ReadJob` does that in two
steps.

```
open():   rewind → read the leading TOC → rewind                                  (no passphrase)
queue():  rewind → leading TOC → per file: read, decrypt, checksum in one pipe → trailing TOC → check → compare → rewind
```

## Design

- **From the begin to the end, nothing skipped or seeked.** The leading TOC says how many files follow, so nothing is
  read behind the trailing TOC (a read at the end of the data latches the `st` driver).
- **The leading TOC must be read cleanly**, or the tape is not used (`open()` raises `RuntimeError` with the reason).
  A cartridge memory with another fingerprint is reported in `messages` and the log, and stops nothing.
- **The trailing TOC decides.** It must be a TOC, open with the same passphrase, describe the same plan
  (`TableOfContent.differences()`) and say `COMPLETE`. Otherwise the job is `FAILED`: "The tape is not valid", and
  "The files in the target must not be trusted", whatever the files look like. There is no fallback to a copy in the
  library.
- **The checksum is made while the tape is read** (`dd | openssl -d | tee <file> | openssl sha256 -r`) and compared
  after the trailing TOC has delivered the values. Every file is read once, and the restore is one stream: the thread
  limit takes no part in it. The target must write at the tape rate.
- **Refused up front**, before anything is created: a wrong passphrase (`TOC_WrongPassphrase`, the operator may try
  again), a leading TOC that says `FAILED` or `BLANK`, an invalid block size in the header, a key that is not hex, a
  file that already exists in the target, a target mount that is too small. `File.Restore()` keeps every path inside
  the target directory.
- **The passphrase is held only until the trailing TOC is checked** or the job closes.
- The first look at a tape is a job of the host (its fingerprint is not known yet); the restore belongs to the
  fingerprint of the tape.
- With a library, both TOCs are kept opened after a good restore (`leading.plain`, `trailing.plain`, mode 0600).
  **They contain every key.** A copy that cannot be kept is a message; the restore is still good.

## How it works

```python
job = ReadJob(drive, "/data/restore", tocDir="/var/lib/tbkd/tocs")
header = job.open()          # fingerprint, created, hostname, body_cipher, ...
job.queue("passphrase")      # TOC_WrongPassphrase: nothing was queued, ask again
job.wait()                   # job.state: NEW, OPEN, RUNNING, COMPLETED, FAILED
```

`COMPLETED` means every entry completed and every file is `IDLE` (checksum matched); `MISMATCH` marks a file whose
checksum differs.

## Research results

50 GiB in 18 files, read without a gap: 15:55 on the LTO-3 with one HDD as target (43 to 78 MB/s, the disk is the
limit), 5:02 and 6:46 on the LTO-8 with a RAID 0 as target. [research/concurrency.md](../research/concurrency.md).

## TODO

- Restore modification time and permissions (not in the TOC yet), and a single file.
- `queue()` creates every target file empty. A cancel has to delete these as well, not only the file being written.
- A tape whose write was stopped fails with the words of `openssl` ("bad decrypt"), not with "the tape is not valid".
- A REST path for open and restore.
- On the LTO-8 a restore (178 MB/s at best) is slower than a write (197 MB/s): find out whether the pipe or the
  target is the limit.

## Tests

[UT_ReadJob](../tests/UT_ReadJob.md), including the round trip on the real drive.
