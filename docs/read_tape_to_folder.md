# read_tape_to_folder

`read_tape_to_folder.py`: restores the tape in the first drive into a directory, as one [ReadJob](backend/ReadJob.md).

## Purpose

The command line way to restore a tape until the REST API can do it; it goes away then.

## How it works

```
python3 read_tape_to_folder.py --target /data/restore [--toc-dir DIR] [--threads 4]
```

1. Reads the leading TOC and shows fingerprint, date and host of the write.
2. Asks for the passphrase (three tries), or takes `TBKD_PASSPHRASE`; a plain tape needs none.
3. Restores every file, prints the state of the job and of every file.

The target must not hold any of the files yet. With `--toc-dir` both TOCs are kept opened after a good restore; they
contain every key. The tape is rewound, never ejected. Exit code 0 only if the job is `COMPLETED`.

Stop tbkd while this runs (see [tbkd](tbkd.md)).

## Tests

None of its own; the job is tested in [UT_ReadJob](tests/UT_ReadJob.md).
