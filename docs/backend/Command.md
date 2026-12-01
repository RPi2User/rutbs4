# Command

`backend/Command.py`: one shell command, described and observed.

## Purpose

Everything tbkd does on the host is a program: `openssl`, `dd`, `find`, `stat`, `findmnt`. `Command` holds the
command line, starts the process when `Job` tells it to, collects its output and reports its state and progress.
It is the unit the job queue schedules.

## Design

- **Only `Job` starts a `Command`.** There is no `wait()`. Whoever needs a result queues the command
  (`Job.Add()`) or runs it as an urgent entry (`Job.Run()`). Start, deadline, kill and log live in one place.
- **A shell command, prefixed with `exec`.** A simple command replaces the shell, so the pid is the program.
  A pipe stays a shell; `TapeDrive` wraps pipes in `bash -o pipefail -c` so that any failing program fails the step.
- **Own process group** (`start_new_session`). `kill()` reaches every program of a pipe. In exchange, Ctrl+C no
  longer reaches the children; command line programs call `Job.KillAtExit()`.
- **Secrets never appear on the command line or in a status.** Keys go through `env` (not visible in `ps`, not in
  `_asdict()`). `stdin` (bytes) is written by a thread and dropped once the process has it; only its size is shown.
  `secret=True` hides STDOUT in `_asdict()` (a decrypted TOC holds every key).
- **Output is text, or hex if it is not.** STDOUT and STDERR are read by threads, line by line. Output that is not
  UTF-8 switches the command to `raw`: the whole output becomes one hex string. `raw=True` asks for that up front
  (a TOC read from tape, an encrypted TOC body).
- **Kill never blocks.** SIGTERM to the group, 100 ms (`KILL_GRACE`), SIGKILL, 100 ms, then the process is given
  up. A process in uninterruptible sleep (hung drive or mount) survives SIGKILL; `running` stays true until it is
  gone. A finished pid is never signalled, the kernel may have reused it.

## How it works

```
Command(cmd, filesize=-1, raw=False, env=None, stdin=None, secret=False)
   └─ Job: start() ── status() on every look ── cleanup() when the process ended
```

| Field | Meaning |
|-------|---------|
| `exitCode` | `-1` until the process ended |
| `stdout`, `stderr` | lists of lines; with `raw` one hex string in element 0 |
| `running`, `didRun` | running now; was started at least once |
| `killed`, `signalled` | `Job` killed it for its deadline; `kill()` was called while it ran |
| `status_msg` | what went wrong around the process (decode error, kill, deadline) |
| `progress()` | 0 to 1: bytes read (`rchar` of `/proc/<pid>/io`, the maximum over the programs of a pipe) of `filesize`, or elapsed time of `expected_ms`; `1` after a good end, `-1` if nothing tells |

Helpers: `quote(path)` makes any path safe for the shell (`'it'\''s'`); `feed(data)` sets the standard input of a
command made with `stdin=b""` before it starts (a TOC sealed in a `prepare` hook); `errorLines()` gives STDERR as
text, also for a raw command; `describe()` gives the action and object a job entry shows when it was not named.

## TODO

- `quiet` (print the command on start) is only switched off by tests, as a debugging aid; it can go.
- `reset()` is only used by tests: the code makes a new `Command` for every run (`Job` refuses to queue one object
  twice). It can go together with its tests.
- The JSON key `did_ran` is ungrammatical, but it is part of the TOC on tape; renaming it changes the format.

## Tests

[UT_Command](../tests/UT_Command.md).
