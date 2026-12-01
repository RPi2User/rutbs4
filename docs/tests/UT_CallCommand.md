# UT_CallCommand

`tests/UT_CallCommand.py` tests [CallCommand](../backend/CallCommand.md).

| Test | Scenario | Why |
|------|----------|-----|
| `A_result` | the return value, exit code 0, the call as text | an ioctl step returns data (the chip) |
| `B_failure` | an exception is STDERR and exit code 1, or the `exitCode` of the exception | `TD_Error` codes become the drive state |
| `C_queue` | queued under one drive, calls run in order; a failing one fails its entry | ioctls share the strict order of the drive |
| `D_givenUp` | an urgent call that does not return is `KILLED`; its thread ends later | a hung drive must not hang the caller |
| `E_oneRun` | one object cannot be queued twice; `reset()` makes it startable again | the rule "one command per run" |
| `F_json` | `_asdict()` | the registry shows it |
| `G_progress` | progress is elapsed time of `expected_ms`, 1 when it returned | rewind and eject have no bytes to count |
