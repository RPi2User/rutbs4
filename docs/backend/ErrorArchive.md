# ErrorArchive

`backend/ErrorArchive.py`: the job lists that failed, kept in memory.

## Purpose

Results in `Job` live only until their caller asks for something new. A failure must stay visible longer, until an
operator has seen and deleted it. `Job.errors` is the one instance.

## Design

- **The same failure counts up.** A list that fails again for the same caller with the same reasons (action,
  affects, exit code, message of every entry that failed) is the same error: `count` goes up, `last` and the
  entries are replaced. A drive that fails at every heartbeat is one error, not thousands.
- Only the entries that ran (or whose `prepare` failed) are reasons; entries that failed because the list was
  aborted only followed.
- At most `KEEP` (200) different errors; the one that happened least recently goes first.
- In memory only. A restart of tbkd deletes the archive, as does the operator (`DELETE /host/errors`).

## How it works

| Member | Effect |
|--------|--------|
| `add(caller, entries, failed)` | records a finished list, returns the id of its error |
| `list()` | every error, the most recent last: `id`, `caller`, `count`, `first`, `last`, `errors`, `entries` |
| `delete(id)`, `clear()` | removes one (`False` if unknown) or all (returns how many) |

The reason of an entry is the error of its `prepare`, else the last line of its STDERR (at most 500 characters),
else its `status_msg`.

## Tests

Covered by [UT_Job](../tests/UT_Job.md) (`BD`, `BE`) and [UT_Host](../tests/UT_Host.md) (`AN`).
