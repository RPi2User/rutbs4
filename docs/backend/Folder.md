# Folder

`backend/Folder.py`: every file below one directory, in tape order.

## Purpose

A write request names a directory. `Folder` turns it into the list of `File` objects that goes to tape and into the
TOC, and queues the phases of every file.

## Design

- **All or nothing.** If anything below the directory cannot be read (`find` exits non-zero or times out after 60 s),
  or is neither a regular file nor a directory (symlink, pipe, socket, device), the folder is refused with
  `SystemError`. A file missing without a word would make a tape `COMPLETE` that is not. A name that is not a line of
  UTF-8 text raises `FileNotFoundError`. Empty directories are not recorded.
- **Tape order: largest file first, equal sizes by relative path.** The order does not depend on `find` or on
  timing. The largest file keeps the drive busy longest while the checksums of the smaller ones run, so the drive
  does not run dry after the first file.
- **`File.id` is the tape file number**, counting from 1; tape file 0 is the leading TOC.
- Checksum type and encryption mode are fixed when the folder is made (read-only properties). The only change
  allowed is `removeEncryption()`, before anything is queued. Every file still has its own key.

## How it works

| Member | Effect |
|--------|--------|
| `Folder(path, checksumType=SHA256, encryptionMode=NONE)` | scans with two `find` calls (what is not allowed, then the files), sorts, numbers |
| `queueWrite(drive, runlist)` | per file `Validate()` then `Write()` depending on it; returns the ids of the writes |
| `removeEncryption()` | every file plain, no key |

Each write depends only on its own checksum, so checksums run ahead of the drive as far as the thread limit and the
rule "an idle drive is fed first" (see [Job](Job.md)) allow. With a runlist, a failing file stops every file after it.

## Tests

[UT_Folder](../tests/UT_Folder.md); the complete list in the TOC in [UT_WriteJob](../tests/UT_WriteJob.md) (`M`).
