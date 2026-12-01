# UT_Command

`tests/UT_Command.py` tests [Command](../backend/Command.md) and the urgent entries of `Job`. Needs `ping`, `dd`, `cat`.

| Test | Scenario | Why |
|------|----------|-----|
| `AA_create`, `AB_validation` | defaults of a new command; starting an empty one raises `ValueError` | an empty command must never reach the shell |
| `AC_start`, `AD_start` | a quick command completes; a long one (`ping`) runs in the background | a scheduler tick must never block on a process |
| `AE_Wait` | `Job.Run()` returns the finished command | the one way to wait for a result |
| `AF_STDOUT`, `AG_STDERR` | both streams are captured line by line | checksums and errors are read from them |
| `AH_IO`, `AI_IO_256` | `/proc/<pid>/io` is read while `dd` copies 128 and 256 MiB | the progress of a tape step |
| `AJ_Deadline` | `Job.Run()` with a 1 s deadline returns after 1 s, not after the 10 s of the command; `killed`, a reason, state `KILLED` (not `FAILED`) | a hung system command (mount, drive) must not hang the backend |
| `AJ_Urgent` | a quick urgent command completes without the scheduler thread | urgent entries are used where no scheduler runs |
| `AK_Kill`, `AK_KillPipe` | a running command is killed; every program of a pipe dies, and a program that left the group with STDOUT open does not block | killing only the shell once left `openssl` and `dd` writing and blocked the job lock for good |
| `AL_HEXOUT`, `AM_HEXERR`, `AO`..`AR` | binary output becomes hex, also mid-stream after a decode error (with a message), with CR/LF and every byte value | a TOC read from tape is bytes until it is checked |
| `AN_cleanup` | `reset()` clears the results | a command object can be run again in tests |
| `AS_env` | a variable from `env` reaches the process and never appears in `str()` | keys travel this way |
| `AT_quote` | spaces and single quotes in a path survive the shell | file names are arbitrary |
| `AU_stdin`, `AV_stdin_binary` | input arrives byte for byte; an empty input is an input; no input is `/dev/null` | the TOC goes through `openssl` on stdin; a command must never wait for a terminal |
| `AW_stdin_big` | input and output far bigger than the 64 KiB pipe buffers | a big TOC must not deadlock |
| `AX_stdin_unread`, `AY_stdin_deadline` | a process that never reads its input, or is killed, leaves no stuck writer; the exit code tells the truth | the writer thread must always end |
| `AZ_stdin_is_secret` | only the size of the input is shown, and it is released after the start | the input may hold every key |
| `BA_progress`, `BB_progress_pipe` | progress from bytes or expected time, `-1` if unknown, 1 at a good end; the programs of a pipe are counted, not the shell | a frontend shows the progress of encrypted writes |
| `ZZ_errorLines` | STDERR is text also for a raw command | log and error messages must be readable |
