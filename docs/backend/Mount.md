# Mount

`backend/Mount.py`: the mounted file systems, as `findmnt` reports them.

## Purpose

A restore must not start if the target cannot hold the files, and the host status shows the free space of every
file system. Both read `findmnt` through this class.

## Design

- `findmnt` with JSON output and sizes in bytes (`-J -b`), run as an urgent job entry (`Job.Run()`, 2 s deadline).
  A `findmnt` that fails or times out gives an empty list, never an exception.
- `list()` uses `-D` (the `df` view); `of(path)` uses `-T`, the file system that holds an existing path.

## How it works

| Member | Result |
|--------|--------|
| `Mount.list()` | every mounted file system: `filesystem`, `fstype`, `size`, `used`, `avail`, `mountpoint` |
| `Mount.of(path)` | the `Mount` that holds `path`, `None` if `findmnt` finds none |

Users: `ReadJob._check()` compares `avail` with the sum of the file sizes; `Host` reports all mounts except
`tmpfs`, `devtmpfs` and `efivarfs`.

## Tests

No test file of its own: [UT_AsDict](../tests/UT_AsDict.md) checks its JSON, [UT_Host](../tests/UT_Host.md) the
filtered list, [UT_ReadJob](../tests/UT_ReadJob.md) the space check.
