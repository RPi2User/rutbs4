# File

`backend/File.py`: one file on disk, the core object of a write and a restore. `File`, `FilePath`, `FileState`.

## Purpose

A file goes through every phase itself: its checksum is made, it is written to tape encrypted, it is read back
decrypted and its checksum is compared. `File` builds each phase as one job entry, keeps the entry, and derives its
state and results from them. Its JSON is the entry of the file in the TOC.

## Design

- **A phase only queues.** `Validate()`, `Write()` and `Read()` build one command, hand it to `Job` and return the
  entry id; the next phase passes it as `dependsOn`. There is no second, blocking way to run a phase.
- **The state is derived, never set.** Reading `state`, `cksum` or `encryption_scheme` takes over the results of
  finished entries first, so nothing is stale.
- **The file keeps its entries** (`entries`, the phase and its `Entry`), not their ids: the registry may forget a
  finished entry before anybody read the file (the next job of the tape or host recycles it), and its result still
  counts. An entry flushed unfinished never ends and says nothing (`Job.Flushed()`).
- **No encrypted copy.** Encryption and decryption are part of the tape step (see [Encryption](Encryption.md)); the
  original is never touched.
- **A phase with nothing to do returns `dependsOn`** (checksum `NONE`, and `Write`/`Read` of an empty plain file), so
  the chain stays intact.
- **An empty plain file has no tape file.** `dd` writes nothing, so the driver writes no file mark either; writer and
  reader both leave it out (`onTape`). An encrypted empty file is never empty on tape (salt header).
- **The size must be known.** It is read with `stat` (urgent entry, 60 s deadline). A size that cannot be read
  raises `OSError`: a file of unknown size must not become an empty one, which would not be written at all.
- **A restored file stays inside the target.** `Restore()` refuses a relative path that leaves the target directory
  after symlinks are resolved, and validates the key before anything is created.

## How it works

| Member | Effect |
|--------|--------|
| `File(id, path, context)` | `FileNotFoundError` if the file does not exist; reads the size, makes a SHA256 checksum and a new AES256CBC key |
| `Validate(runlist, dependsOn, drive, waitFor, targetLater)` | no checksum yet: make it (`CKSUM_CALC`); else compare (`VALIDATING`); `targetLater`: compare with a value set later |
| `Write(drive)` | `openssl ... < file \| dd of=<nst>` (`WRITE`) |
| `Read(drive, target, blocksize, checksum)` | `dd if=<nst> \| openssl -d > target` (`READ`); with `checksum` also `\| tee target \| openssl sha256 -r`, and the next `Validate(targetLater=True)` only compares |
| `Restore(entry, targetDir)` | a `File` built from its TOC entry: `<targetDir>/<rel_path>` is created empty, size, checksum and key come from the TOC |
| `touch()`, `remove()`, `readSize()` | instant file system operations, no job |

`FilePath` splits a path into `path`, `context` (the input directory), `rel_path`, `name` and `parent`; all are in
the TOC. `where` is the file `Validate()` reads: the original, or the restored file after `Read()`.

```
IDLE -> QUEUED -> CKSUM_CALC | VALIDATING | WRITE | READ -> IDLE
                                                       \-> MISMATCH | ERROR (final)
```

A phase on a file in `ERROR`, `MISMATCH` or `REMOVED`, and a second `Validate()` while one is pending, raise
`RuntimeError`.

## TODO

- Restore modification time and permissions; the TOC does not record them yet.
- Restore a single file. Positioning (SCSI SPACE) was removed with the rule "read from begin to end"; this needs a
  decision.
- `File.Get()`: fetch the file from an S3 bucket (horizon).
- `last_command` (the `stat` of the size) ends up in every TOC entry and says little.

## Tests

[UT_File](../tests/UT_File.md); as part of a folder and a job in [UT_Folder](../tests/UT_Folder.md),
[UT_WriteJob](../tests/UT_WriteJob.md), [UT_ReadJob](../tests/UT_ReadJob.md).
