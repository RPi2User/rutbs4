# Tests

Plain `unittest`, one file per module in `tests/`. Each file has a document here with its scenarios and why each one
matters; the document of a module only links to it.

## Running

```
./UnitTest.sh                               # all, from anywhere; exit code != 0 if a test failed
python3 -m unittest tests.UT_Job            # one file
python3 -m unittest tests.UT_Job.UT_Job.test_AC_Chain
```

`UnitTest.sh` is `python3 -m unittest discover -s tests -p 'UT_*.py' -t .`, run from the repository root.

## Rules

- **No test touches a real drive unless asked.** The drive of the tests is `FakeTapeDrive`: a regular file as
  device, shell commands in place of the ioctls, nothing asked of the host's sysfs ([fixtures](fixtures.md)).
- **Tests on the real drive** run only with `TBKD_TEST_TAPE=1`. `UT_ReadJob` E and F **overwrite the tape in the first
  drive from its begin**; `UT_Tape` JA only reads the chip. None of them ejects. `TBKD_TEST_MOUNT` names the mount
  point for their files (default `/dev/shm`).
- **Fixtures are made at run time** in a temporary directory, from a seeded generator (the same bytes every time),
  and removed after the test class. Nothing is searched on the disk of the host.
- **The log is silenced** for all tests (`tests/__init__.py`); a test that checks the log sets up its own.
- Tests named `A..`, `B..` are ordered by topic; letters are not a sequence the tests depend on.

## Requirements

| Needed | By |
|--------|----|
| `openssl` | every test that checksums, encrypts or seals a TOC |
| `dd`, `bash`, `tee` | the fake tape and the pipes of `TapeDrive` |
| `ping` | `UT_Command` (a command that runs long enough to be observed) |
| Flask, psutil (and Flasgger) | `UT_Host`, `UT_Tbkd`; skipped without them |

## TODO

Most tests print a marker such as `C_QUEUE` when they pass; unittest reports that already. The markers can go.

## Documents

| Module | Test |
|--------|------|
| fixtures | [fixtures.md](fixtures.md) |
| `Version` | [UT_Version](UT_Version.md) |
| `Command` | [UT_Command](UT_Command.md) |
| `CallCommand` | [UT_CallCommand](UT_CallCommand.md) |
| `Job`, `ErrorArchive` | [UT_Job](UT_Job.md) |
| `Log` | [UT_Log](UT_Log.md) |
| `Checksum` | [UT_Checksum](UT_Checksum.md) |
| `Encryption` | [UT_Encryption](UT_Encryption.md) |
| `File` | [UT_File](UT_File.md) |
| `Folder` | [UT_Folder](UT_Folder.md) |
| `TableOfContent` | [UT_TableOfContent](UT_TableOfContent.md) |
| `TapeType` | [UT_TapeType](UT_TapeType.md) |
| `Tape`, `CartridgeMemory` | [UT_Tape](UT_Tape.md) |
| `TapeDrive`, `TD_Ioctl` | [UT_TapeDrive](UT_TapeDrive.md) |
| `TD_Pool` | [UT_TD_Pool](UT_TD_Pool.md) |
| `Fingerprint` | [UT_Fingerprint](UT_Fingerprint.md) |
| `WriteJob` | [UT_WriteJob](UT_WriteJob.md) |
| `ReadJob` | [UT_ReadJob](UT_ReadJob.md) |
| `FormatJob` | [UT_FormatJob](UT_FormatJob.md) |
| `BlockSizeBenchmark` | [UT_BlockSizeBenchmark](UT_BlockSizeBenchmark.md) |
| `Host` | [UT_Host](UT_Host.md) |
| `tbkd.py` | [UT_Tbkd](UT_Tbkd.md) |
| `logd.py` | [UT_Logd](UT_Logd.md) |
| `journal_to_gantt.py` | [UT_Gantt](UT_Gantt.md) |
| the `_asdict()` rule | [UT_AsDict](UT_AsDict.md) |
