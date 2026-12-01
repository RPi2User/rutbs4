# CallCommand

`backend/CallCommand.py`: a Python function that the job queue treats like a process.

## Purpose

Rewind, eject, load and the cartridge memory are ioctls, not programs. They still have to run in the queue of their
drive, in order, with a deadline and a log entry, like a `dd`. `CallCommand(TD_Ioctl.rewind, "/dev/nst0")` makes such
a call a `Command`, so `Job` needs no second kind of work.

## Design

- The function runs in a daemon thread; `status()` takes the result over when it returned.
- Return value → `result`, exit code 0. An exception → its message in `stderr`, exit code = its `exitCode`
  attribute (`TD_Error` carries the code of a step) or 1.
- **A function cannot be interrupted.** `kill()` only notes it. `Job` gives the entry up (`KILLED`) at its deadline;
  the thread ends whenever the function returns.
- `describe()` derives the log action from the function name: `readAttributes('/dev/nst0')` becomes
  `READ_ATTRIBUTES` on `/dev/nst0`.
- Progress has no bytes to count: it is the elapsed time of `expected_ms`, which `TapeDrive` sets per step.

## Tests

[UT_CallCommand](../tests/UT_CallCommand.md).
