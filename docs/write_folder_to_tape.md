# write_folder_to_tape

`write_folder_to_tape.py`: writes a directory to the tape in the first drive, as one [WriteJob](backend/WriteJob.md).

## Purpose

The command line way to write a tape until the REST API can do it; it goes away then.

## How it works

```
TBKD_PASSPHRASE=... python3 write_folder_to_tape.py --dir /data/in [--toc-dir DIR] [--checksum sha256]
        [--encryption aes256cbc] [--threads 4] [--interval 30] [--eject]
```

| Option | Default | |
|--------|---------|---|
| `--dir` | required | the directory, sub directories included |
| `--toc-dir` | none | TOC library that gets both TOCs |
| `--checksum` | `sha256` | `md5`, `sha256`, `sha512`, `none` |
| `--encryption` | `aes256cbc` | `aes128cbc`, `aes256cbc`, `aes128ctr`, `aes256ctr`, or `none`: no passphrase, plain TOC |
| `--threads` | 4 | thread limit of the job queue; on a single disk 1 is right |
| `--interval` | 30 | seconds between two progress lists (finished entries and what runs) |
| `--eject` | off | eject after a successful write |

The passphrase comes from `TBKD_PASSPHRASE` or a prompt. The tape must be formatted ([format_tape](format_tape.md)).
The job journal goes to stderr (`Log`), the result to stdout. Exit code 0 only if the job is `COMPLETED`. Ctrl+C and
SIGTERM end every command the program started.

Stop tbkd while this runs (see [tbkd](tbkd.md)).

## Tests

None of its own; the job is tested in [UT_WriteJob](tests/UT_WriteJob.md).
