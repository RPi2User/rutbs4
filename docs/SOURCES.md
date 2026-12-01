# Source Overview

One short section per source file: what it does, how to use it, what to watch out for.
State: working tree of 2026-11-18. Where the project is heading: [DESIGN.md](DESIGN.md).

## Big picture

tbkd writes files to LTO tape. Everything is done by shelling out to standard tools
(`dd`, `openssl`, `find`, `stat`) and ioctls on the tape device (`TD_Ioctl.py`); Python only builds the command strings and
tracks their state.

```
WriteJob / ReadJob               <- one write / restore request: the whole run list
  ├─ TapeDrive ── Tape           drive + inserted tape (found by TD_Pool)
  ├─ Folder ── File              what to write
  │             ├─ Checksum
  │             └─ Encryption ── Key
  ├─ TableOfContent              JSON description, first and last file on tape
  └─ Job                         runs the queued Commands
All of the above use Command (subprocess wrapper); only Job starts one.
```

There are two generations of code in the repository:

| Status | Files |
|--------|-------|
| **Current**, importable, unit tests pass | `Version`, `Command`, `Checksum`, `Encryption`, `File`, `Folder`, `Mount`, `Job`, `Tape`, `TapeDrive`, `TD_Pool`, `TableOfContent`, `WriteJob`, `ReadJob`, `write_folder_to_tape.py`, `read_tape_to_folder.py`, `logd.py`, `tbkd.py`, `Host`, `Response` (the last three need `flask`, `Host` also `psutil`, `tbkd.py` also `flasgger`) |
| **Archived** in `rest/`, unchanged, not runnable | `Host`, `Response`, `rbs_backend.py`, `UT_Host.py` — the old REST layer. Still written against the package `tbk`, which no longer exists. Its paths are ported one by one. |

Conventions used by all current classes:

- `_asdict()` returns a JSON-ready dict, `__str__()` returns it as a JSON string,
  always `json.dumps(..., indent=2)`. The keys are snake_case, nothing is wrapped in an envelope.
  Static classes (`Version`, `Job`) have a static `_asdict()` and no `__str__()`. `UT_AsDict` checks the rule.
- Creating an operation (`Checksum.create()`, `File.Write()`) only
  **builds** the `Command`. `Job` starts it. `File` hides the lower classes: it queues their
  commands and derives its state from the Job entries.

---

## backend/

### Version.py

The backend version in one place. `Version.text()` → `"4.0.0"`, `Version.word()` → the
16 bit value `0x4000` (4 bit major, 4 bit minor, 8 bit bugfix), `Version.fromWord()` back.

### Command.py

Wrapper around one shell command (`subprocess.Popen`, `shell=True`). Base of everything else.

- `Command(cmd, filesize=-1, raw=False, env=None, stdin=None)` — does not start anything.
- `env` adds environment variables. Use it for secrets: they do not appear in `ps` or in
  `_asdict()`.
- `Command.quote(path)` wraps a path in single quotes; use it for every path in a command.
- `stdin` (bytes) is written to the standard input by a thread and released once the process has
  it, so a second run needs a new `Command`; only its size (`stdinSize`) is shown. Without `stdin`
  the input is `/dev/null`.
- `start()` runs it in the background, but only `Job` calls it. There is no `wait()`: use
  `Job.Add()` or `Job.Run()`. Every command has a process group of its own; `kill()` sends SIGTERM to
  the whole group (every program of a pipe), 100 ms later SIGKILL, then gives up
  (`killed` is set by `Job` when a deadline was missed). `reset()` clears the results,
  `status()` refreshes all fields.
- Results: `stdout` / `stderr` (list of lines), `exitCode` (`-1` = not finished; `exit_code` in the JSON), `running`,
  `didRun`.
- `raw=True` stores the output as one hex string in `stdout[0]`. Output that is not valid
  UTF-8 is switched to hex automatically.
- While running, `/proc/<pid>/io` is read into `io` (progress information for `dd`).
  `filesize` is only carried along so a frontend can compute progress.

Notes:
- The command is prefixed with `exec`, so only one simple command works. Wrap anything
  with `;`, `&&` or pipes in `sh -c '...'`.
- `quiet` defaults to `True`; set it to `False` to print the command on start.

### Checksum.py

Checksum of one file via `openssl <md5|sha256|sha512> -r`.

- `Checksum(file_path, type=SHA256)`, `setType(type)`.
- `create()` prepares a new calculation, `validate(target)` prepares a comparison against a
  known value; `Job` runs it and `_status()` stores the result in `value`. Each builds a new
  `Command`, so the type can be changed at any time and the Job queue never sees the same
  object twice.
- States (`ChecksumState`): `IDLE`, `CREATE`, `VALIDATE`, `MISMATCH`, `ERROR`.
- `ChecksumType.NONE` turns `create()` into a no-op.

Notes:
- `ERROR` is permanent, there is no way to reset it.
- `_status()` is "private" by name but is the method callers use to collect the result
  after the command was run by `Job`.

### Encryption.py

File encryption via `openssl aes-{128,256}-{cbc,ctr} -pbkdf2`.

- `Key(length=KeyLength.medium)` generates a random key and IV with `secrets.token_hex()`.
  Both are hex strings in `value` / `iv`.
- `Encryption(key, mode=E_Mode.AES256CBC)` makes no command and no file. `filter(decrypt=False)` is the program
  that sits in the pipe of the tape step (standard input to standard output, key from the environment, see `env`).
- `E_Mode.NONE`: `filter()` is `""`, the tape step has no pipe.

Notes:
- The key is used as a passphrase (`-pass env:TBKD_KEY`), not as raw key. openssl derives
  the real AES key from it, so `KeyLength` does not have to match the AES mode.
- The key is not on the command line, but `Key._asdict()` still prints key and IV.

### File.py

One file on disk, which goes through all phases itself.

- `FilePath(path, context)` — splits a path into `path`, `name`, `parent`, `relPath`
  (relative to `context`; `rel_path` in the JSON) and checks that the file exists.
- `File(id, path, path_context, createFile=False)` — raises `FileNotFoundError` if the file
  does not exist. Reads the size and creates a default `Checksum` (SHA256) and `Encryption`.
- Phases: `Validate()`, `Write(tapeDrive)`, `Read(tapeDrive, target)`. Each builds one `Command`, hands it to `Job`
  and returns the entry id. `Write()` and `Read()` encrypt and decrypt in the pipe to and from `dd`, there is no
  encrypted copy; pass the id as `dependsOn` to the next phase. All take `runlist` and `dependsOn`. A phase with
  nothing to do (checksum NONE, encryption NONE) returns `dependsOn`.
- `Validate()` creates the checksum if there is none yet, else it compares to the stored one.
  The same call is the check after a restore.
- `state` (`FileState`) is derived from the Job entries: `IDLE`, `QUEUED`, `CKSUM_CALC`,
  `VALIDATING`, `WRITE`, `READ`, and the final `MISMATCH`, `ERROR`
  (`REMOVED` after `remove()`). Reading `state`, `cksum` or `encryption_scheme` takes over
  the results of finished phases, so nothing is stale.
- `path` stays the original file, `where` is the plain file `Validate()` looks at (the original, or the restored one).
  There is no encrypted copy: `Write()` and `Read()` encrypt and decrypt in the pipe to and from `dd`.
- File system: `touch()`, `remove()`, `readSize()`. They are instant and need
  no Job.

Notes:
- A second `Validate()` while the first one is still pending, and
  any phase on a file in `ERROR` / `MISMATCH` / `REMOVED`, raises `RuntimeError`.
- `Read()` reads at the current tape position. Positioning by tape file number comes with
  the TapeDrive.
- A `File` can only be built for a file that exists. Restoring from a TOC on another machine
  needs a way to build one from the TOC entry (not done).
- `readSize()` raises `OSError` if the size cannot be read (60 s deadline): a file of unknown size must not
  become an empty one, which has no tape file.
- `Restore()` refuses (`ValueError`) a key or iv that is not plain hex digits: it comes from the tape and ends up in a command.
- Every `File` generates its own `Key`, which costs two `openssl` calls; `Folder` keeps it.

### Folder.py

All files below one directory, sub directories included, sharing one checksum type and
one encryption mode. Every file has its own key and IV. The files are sorted by size, the largest first, equal sizes by
relative path (the tape order); `File.id` counts from 1: it is the tape file number, tape file 0 is the TOC.

- `Folder(path, checksumType=SHA256, encryptionMode=E_Mode.NONE)`. Both are decided with the
  request and read-only afterwards (assigning raises `AttributeError`); build a new `Folder`.
- `queueWrite(tapeDrive, runlist="")` queues, per file, the phases `Validate()` → `Write()` (the encryption is part of the
  write) and returns the ids of the tape-write entries. Nothing is started here. The checksums are not held back, they run
  ahead of the drive as far as the thread limit allows. With a runlist id, a failing file stops the files after it.

Notes:
- All or nothing: `SystemError` if `find` could not read everything, or if anything is neither a regular file nor a
  directory (symlink, pipe, socket, device); `FileNotFoundError` for a name that is no line of UTF-8 text. Empty directories
  are not recorded.
- The checksum is taken from the plain file, before encryption.

### Job.py

Global scheduler for `Command` objects. `Job` is used as a singleton: all methods are
static, the queue is shared process-wide. One queue for the whole host is what keeps the
thread limit.

- `Job.Add(cmd, tape="", dependsOn="", runlist="", always=False, prepare=None, waitFor=None, drive="", action="", affects="")` → entry id.
  `drive` is the wwid of the drive whose request this is (a tape entry gets it from `tape`);
  `Job.Registry(drive=)` and `Job.Flush(drive=)` filter by it.
  An entry may depend on one parent and wait for more entries (`waitFor`, a list of ids, for example
  "all checksums are done"). All of them must be added first and `COMPLETED`; one `FAILED` fails the entry.
- `runlist` groups the entries of one request. If one of them fails, the entries of that
  runlist which have not started yet fail too; `always=True` marks closing steps that
  still run.
- `Job.Work(delayMs)` starts a background thread that calls `Job.Refresh()` periodically;
  `Job.Stop()` ends it. `Job.Refresh()` can also be called by hand (the tests do this).
- `prepare` is called right before the command starts, e.g. to write the file it reads (the
  last TOC). If it raises, the entry `FAILED` with the reason in `error`, the command never ran.
  `Job.Failed(runlist)` tells whether an entry of a runlist failed (closing steps do not count).
- `Job.Wait(ids, timeoutSec=0)` blocks until the entries are finished (drives `Refresh()`
  itself), `Job.Get(id)`, `Job.Registry()`, `Job.Flush(killRunning=True)`.
  `Job.KillAtExit()` for command line programs: Ctrl+C, SIGTERM or a closed terminal end the running commands
  too (they have process groups of their own, so the signal does not reach them by itself).
- Entries are found by id in a dict (`Job.index`), nothing searches the queue per entry: 10000 files are queued in 0.3 s.
- Entry states: `WAITING_FOR_PARENT → READY4EXEC → RUNNING → COMPLETED | FAILED`.
  A failed parent fails all of its children.
- `Job.Add(cmd, urgent=True, deadlineMs=2000)` / `Job.Run(cmd, deadlineMs)` start a system command at once,
  outside the queue and the thread limit; a late one is killed (state `KILLED`). They live in `Job.urgent`.
- Scheduling: a tape device runs one entry at a time, strictly in the order of `Add()`.
  Everything else is limited by `Job.limit` (default: CPU count). Priority: tape entries,
  then entries that lead to a tape entry, then the rest.

Notes:
- Finished entries stay until their caller asks for something new (`Job.NewList()`, `Job.Recycle()`) or `Flush()`;
  failed lists are kept in `Job.errors`.
- [JOB.MD](JOB.MD) tells the whole story; this section is the short version.

### ErrorArchive.py

The failed job lists, in memory. `add(caller, entries, failed)`: the same failure of the same caller counts up (`count`,
`first`, `last`, the entries of the last time), at most `KEEP` (200) different ones. `list()`, `delete(id)`, `clear()`.
`Job` fills it, `Job.Errors()` / `Job.Forget()` are the way to it.

### Log.py

One logger per domain (`REST`, `TAPE`, `JOB`, `TOC`, `SCHED`), all to stderr. What is logged is a `LogEntry`: `action`,
`affects`, and where they say something `event`, `state`, `elapsed_ms`, `change`, `job`, `status`, `exit_code`, `details`,
`stderr`, `traceback`. The text is made from them, in two columns: what happened (28 characters), what it concerns, and below
that what went wrong. Under systemd a line is `<priority>DOMAIN text` (journald adds the time, `journalctl -p err` works), in a
terminal it gets time and level in front. `TBKD_LOG=TAPE=DEBUG,REST=WARNING` sets the level per domain, the rest stays INFO.
`Log.setup()` is called once from `main()`, the backend only calls `Log.get("TAPE").info(LogEntry(...))`; a plain text, as a
library writes it, becomes the action `MESSAGE`.
In a terminal (not a file, not the journal, not with `NO_COLOR`) the level is coloured, `TAPE` (cyan) and `CPU` (magenta) of a job
have colours of their own and a state is green (COMPLETED), red (FAILED) or yellow (KILLED, REFUSED).
`TBKD_LOGD=http://127.0.0.1:5534/log` sends every entry to the log service as well (a thread does it, a missing service stops nothing).
The service itself must not have it set.
The newest 10000 entries (`Log.KEPT`) stay in memory, `Log.entries(after)` returns them as dicts with `number`, `time`, `domain`,
`level` and the fields of the entry; a number is higher than every earlier one, also after a restart.

### TapeType.py

What a kind of tape is. `E_TapeType`: `UNKNOWN` (default, a tape whose density nobody knows), `CUSTOM` (the override, with the
capacity and rate of the operator), `LTO_1` … `LTO_10` and `LTO_7_M8`. `TapeType` holds `native_capacity` (bytes), `native_rate`
(ideal bytes/s) and `density` (SCSI density code). `TapeType.of(E_TapeType.LTO_3)` is the prepared data, `TapeType.detect(0x44)` finds
the type by the density code of `MTIOCGET`, `TapeType.custom(capacity, rate)` makes your own. LTO-11 and newer are `UNKNOWN`.

### Tape.py

Describes the inserted tape: its `TapeType` and its state. `Tape()` is no tape, `Tape(TapeType.of(E_TapeType.LTO_3))` a tape that can be
written, `Tape(TapeType.detect(0x5E), write_protect=True)` one that cannot.

- Fields: `type` (`TapeType`), `write_protect`, `begin_of_tape`, `state` (`NO_TAPE`, `WRITE_PROTECT`, `ONLINE`, `UNKNOWN`, `NOT_READY`, `UNLOADED`),
  `override` (the operator said what it is), `blocksize`, `cartridgeMemory`.
- The tape knows what happens to it, `TapeDrive` only tells it which step it was: `Tape.of(status, sense)` (what the driver says),
  `rewound()`, `loaded()`, `moved()` (only a rewind says begin of tape), `refusal()` (why a job cannot start, `""` if it can).

### TapeDrive.py

One tape drive. It does four things, each one a step in the Job queue that returns the entry
id (pass it as `dependsOn`): `Rewind()`, `Eject()` and `Load()` (through the `st` driver, see `TD_Ioctl.py`), `Write(source, blocksize="")`
(`dd` to the `nst` device, one tape file) and `Read(target, blocksize="")` (`dd` from the `nst` device, the
next tape file); `WriteRandom(size, blocksize)` writes test data for the block size benchmark. There is no `mt` and no sg3_utils.
The comment of the class explains the SCSI commands and is worth reading.

It logs in the domain `TAPE`, the drive is what the entry affects: what the operator asked (`EJECT QUEUED`, INFO), what came out of
it (`EJECT COMPLETED`, `LOAD COMPLETED`; a step that failed is an ERROR with its state and the last line the call wrote, for a SCSI
error that is the sense), a reservation, a change of the tape and a refused job. The detail (`REWIND COMPLETED`, changes of the
state of the drive, `Write` and `Read` queued) is DEBUG.

- `TapeDrive(path, generic_path, blocksize="128K", paths=None, wwid="", reserve=False)` (`TD_Pool` sets `reserve`: the drive is
  reserved before its tape is asked) —
  `path` is the non-rewinding device (`/dev/nst0`), `generic_path` the SCSI generic device
  (`/dev/sg0`), information only, nothing opens it. The constructor asks vendor / model (sysfs), the serial and the tape (ioctls).
  `wwid` is the id the kernel gives the logical unit (read from sysfs if not given), `paths` all
  `(nst, sg)` pairs of a drive with several cables, `id` the key for the Job (`wwid`, else the path).
- All steps take `runlist`, `dependsOn`, `always` and `prepare` (see Job) as keywords.
- `state` (`TD_State`) is derived from the Job entries: `IDLE`, `QUEUED`, the running step, or if the last finished step
  failed `ERROR`, `NO_TAPE`, `BUSY`, `NOT_READY` or `UNLOADED` (the last four from a rewind, an eject or a load); the next good step clears it.
  The tape follows the steps (`Tape.rewound()` etc.); a good rewind turns an `UNKNOWN` tape into `ONLINE`, an eject makes a new, empty `Tape()`.
- `refreshTape()` asks again what tape is in the drive (`MTIOCGET`), the jobs do it before they start. If nobody answers (the drive is
  busy, hung, or no tape drive) what is known is kept and a tape is `E_Tape.UNKNOWN`; that is no reason to refuse a job.
- `TapeDrive.blockBytes("256K")` validates a block size, it may come from the clear text header of a tape. A TOC is always written and read in `TapeDrive.TOC_BLOCK` (64K).
- `tapeOverride(Tape(...))` tells a drive that cannot say what tape it holds (`tape.override`, until it is ejected). Without hardware only the tests go:
  `FakeTapeDrive` (`tests/fixtures.py`) asks nobody, `path` is a regular file, `rewindCommand` / `ejectCommand`
  (their command line is the template for every step) replace the ioctls.

Notes:
- **`Read()` must not use `dd iflag=fullblock`** and **nothing may read at the end of the data.**
  `fullblock` swallows the file mark after a short last block and reads on into the next tape
  file (first test: one `dd` returned the TOC and all 15 files in one piece). A read at the end
  of the data makes the kernel driver answer every later read with an I/O error, until its own rewind (`Rewind()`)
  runs. A rewind with `sg_raw` does not help.
- Whether the drive can take a step is not asked before it yet (see DESIGN.md).
- A regular file as tape is truncated by every `Write()`.
- `Eject()` exists and is never part of a test run on the real drive.

- `poll()` is the heartbeat of a drive: nothing while it has orders; else the serial if unknown, the reservation (taken
  again if nobody holds the drive and the operator did not release it) and the tape (`refreshTape(reread=False)`: a tape
  that looks the same stays as it is known, the chip is not read again). The same error is logged once.

### CallCommand.py

A function as a `Command`: `CallCommand(TD_Ioctl.rewind, "/dev/nst0")`. `Job` treats it like a process: `Job.Add()`, `Job.Run()`, dependencies,
runlists, the queue of a drive. The function runs in a thread, its return value is `result`, an exception is `stderr` and the exit code (the
`exitCode` of the exception, else 1). A function cannot be interrupted: `kill()` only notes it, `Job` gives the call up (`KILLED`) and the
thread ends when the function returns.

### TD_Ioctl.py

A static class, the library for everything on the tape device: `rewind()`, `eject()`, `status()` (`MTIOCGET`), `serial()`,
`readAttributes()`, `writeAttributes()` (`SG_IO`), `load()`, `ready()` (TEST UNIT READY and its sense). A refusal is a `TD_Error` (an `OSError`) with
the exit code of a step: 10 (no tape), 11 (busy), 12 (it loads or unloads), 13 (a cartridge is in, but not loaded) or 1 (everything else).
The sense only helps to tell 10, 12 and 13 apart; a drive that says nothing is treated as before (neither ready nor empty = 12). The state is kept
in software, `TapeDrive` does not depend on what a drive answers. No command line any more: the steps are `CallCommand`s, and `TapeDrive` asks
`status()` and `serial()` as urgent calls of `Job` (deadline `ASK_TIMEOUT`).

Notes:
- `readAttributes()` / `writeAttributes()` are the cartridge memory. Both work on the LTO-8 (2026-11-22); on an `aic79xx` HBA the kernel refuses commands of 16
  bytes (`command too long`), READ ATTRIBUTE there ends with host status 0x05.

### TableOfContent.py

The TOC is one JSON document: `{"header": {...}, "body": "<base64>"}`. The header is clear
text (format, version, fingerprint, state, host, blocksize, drive vendor/model/serial, tape,
body cipher); the body holds the folders with all files and their keys, encrypted with the
passphrase of the tape (`openssl aes-256-ctr -pbkdf2`).

- `TOC_Header(tapeDrive, threadCount, fingerprint="", bodyCipher=AES256CTR)` — a random
  fingerprint is created unless one is given. `header.state` is a `TOC_State`
  (`IDLE` / `COMPLETE` / `FAILED`).
- `TableOfContent(folder, header)` — `folder` is the one `Folder` of the request.
- `seal(passphrase)` → the JSON text to put on tape.
- `TableOfContent.keep(library, text, kind)` puts a TOC into the library,
  `<library>/<fingerprint>/<YYYYMMDD_hhmmss>.<kind>.json` (`leading`, `trailing`, with `.plain` for an opened one), mode 0600,
  replaced as a whole. The fingerprint must be a plain name (it may come from a tape).
- `removeEncryption()` — the unencrypted request: `body_cipher` and the mode of every file become
  NONE, the keys are dropped. Before the job is queued and before the first `seal()`. A plain TOC
  is sealed without passphrase (`seal()` refuses one) and its body is the JSON object, not base64.
- `TableOfContent.readHeader(text)` needs no passphrase; `TableOfContent.open(text,
  passphrase)` returns `{"header", "body"}` as dicts, `TOC_WrongPassphrase` if the body
  does not decrypt to JSON. A plain TOC needs no passphrase.

Notes:
- `_asdict()` is the whole TOC in clear text including keys. Tests and debugging only.
- Passphrase goes to `openssl` through the environment, the body through stdin; no plain
  text file is written.
- Not done yet: the trailing TOC on tape and reading a TOC from tape (see DESIGN.md).
- `TOC_Body` is gone.

### TD_Pool.py

Finds the tape drives, from the list of the `nst` devices (`/sys/class/scsi_tape`, else `/dev`). A drive with two SAS cables
shows up as two `nst` devices and is ONE drive: devices are grouped by the `wwid` the kernel publishes, not by the
serial number. The `sg` device, the `wwid`, vendor and model are optional: without an `sg` driver the drives are still found.

- `TD_Pool(sysfs=..., dev="/dev", driveClass=TapeDrive)`, the tests hand in `FakeTapeDrive`.
- `scan()` reads sysfs only (no SCSI command) and returns one dict per drive: `wwid`,
  `vendor`, `model`, `paths` (`[(nst, sg), ...]`, sorted by nst number, `sg` is `""` if there is none).
- The constructor calls `gatherDrives()`: one `TapeDrive` per drive (it queries the drive), kept in `drives`; call it again to look anew,
  a known drive keeps its object and with it its state.
- A drive that cannot be set up costs only itself: an `[ERROR]` in `messages`, tried again at the next search.
- A drive is never hidden: every tape with an `nst` device is listed. Paths that cannot be
  proven to be one drive (no `wwid`, or the same `wwid` with another vendor / model) are
  listed on their own, with a `[WARNING]` in `messages`. Only a tape without `nst` device
  is left out (`[ERROR]`).
- `TapeDrive.id` is the `wwid`, else the path: the Job key.

### Mount.py

One mounted file system from `findmnt`: `filesystem`, `fstype`, `size`, `used`, `avail`,
`mountpoint`. `Mount.list()` returns all, `Mount.of(path)` the one that holds an existing
path (`None` otherwise). `ReadJob` uses it to see whether the target has room; `Host.mounts()` reports them.

### Host.py and Response.py

`Host` is the logic behind the REST API: every public method answers with a `Response` (a Flask response with `_asdict()`
and `__str__()`), `tbkd.py` hands it out as it is. The body is `json.dumps()` of a dict. The last answer is kept in
`Host.response`, except those of `heartbeat()`, `status()` (it contains the last one) and `log()`. One method per path:
`greeter()`, `heartbeat()`, `version()`, `status()`, `drives()`, `mounts()`, `setThreadlimit(count)`, `debug()`, `log(after)`, `jobs()`, `errors()`, `deleteError(id)`, `deleteErrors()`.
`Host(machine_id=..., pool=...)` takes the file of the fingerprint and what finds the drives (the tests hand in fakes).
`start()` starts the heartbeat (every `HEARTBEAT` = 30 s, `beat()` is one), which looks for drives, polls them and takes
load, mounts and the job summary; `status()`, `drives()` and `mounts()` answer with that snapshot and its timestamp.
`shutdown()` is the end of the server: scheduler and heartbeat stop, a running rewind, eject or load is waited for
(`STOP_WAIT`), the rest is stopped (`Job.Flush()`), every drive is released.

### rest/Response.py — archived

`flask.Response` with `_asdict()` / `__str__()`. Used by `Host`.

### rest/Host.py — archived

Host status (CPU, memory, load, drives, mounts via `psutil`, `df`), the thread limit, and
the logic behind the REST API. Still written against the old `tbk` drive class; not
importable.

---

## Top level

### BlockSizeBenchmark.py

The block size benchmark of the tape format (rule and reasons in [TapeFormat.md](TapeFormat.md)). Same
shape as `WriteJob`: `queue()` (refuses no tape / write protected), `wait()`, `state`, `print(bench)`.
For each candidate it queues rewind + `TapeDrive.WriteRandom()`, at the end one more rewind, never an eject.
Destructive on purpose.

```python
bench = BlockSizeBenchmark(td)           # seconds=120 or size=bytes, candidates=None
bench.queue(); bench.wait()
bench.results                            # {block size in bytes: bytes/s} of the candidates that worked
bench.blocksize, bench.note              # "128K", and a warning if only part of the ideal bandwidth is usable
BlockSizeBenchmark.pick(results, ideal)  # the rule alone
```

- A candidate that fails is left out and stops nothing (every step is `always`; a write only depends on the rewind before it).
- `rate(stderr)` takes the speed from the middle of the run, without spin up and spin down.
- Nothing is written to the cartridge memory yet.

### Fingerprint.py

The identity of a tape, see DESIGN.md: `Fingerprint.of(drive)` reads the leading TOC and returns the fingerprint a write puts
on the tape (that of the chip, without one that of the TOC), `ValueError` with the reason if there is no TOC to read.
`Fingerprint.format(drive)` writes a `BLANK` TOC to the begin of the tape (destroys the data) with the fingerprint of the chip or
a new one, which an empty chip gets too. `format_tape.py [--yes]` does it from the command line and asks first.
`WriteJob.queue()` and `ReadJob.open()` read the TOC before anything else; `ReadJob` refuses a `BLANK` tape ("blank, it holds no
files") and only says if TOC and chip differ. `UT_Fingerprint.py` tests it on a fake tape.

### WriteJob.py

The complete run list of one write request, queued in one go:
`rewind → first TOC → per file, the largest first: checksum, encrypt and write in one pipe → last TOC → rewind [→ eject]`.

```python
job = WriteJob(input_dir, td, "passphrase")     # td from TD_Pool().drives[0]
job.queue()      # checks the request, queues everything
job.wait()       # blocks; or poll job.state: NEW, RUNNING, COMPLETED, FAILED
print(job)       # state and the state of every file
```

- `WriteJob(inputDir, tapeDrive, passphrase, tocDir="", checksum=SHA256,
  encryption=AES256CBC, eject=False, unencrypted=False)`. `queue()` takes the fingerprint from the leading TOC of the tape and
  raises `ValueError` if there is none to read.
- No passphrase is refused ("Passphrase for encryption required") unless `unencrypted=True`; then
  the TOC removes all encryption and a passphrase is refused as well (they exclude each other).
  `encryption=NONE` without `unencrypted` is refused too.
- Nothing waits for a checksum but the encryption and the write of the same file, so the tape starts with the first file. The first
  TOC is sealed by a `prepare` hook right before it is written (state IDLE, no checksum values). The last TOC is made the same way after
  the files, with the results and all checksums; its state is COMPLETE, or FAILED if any step failed. Both are equivalent except for the
  state, the checksum values and the command log.
- After a failure (a checksum, a file that cannot be read) no further file is written, the closing rewind runs and, if the first TOC
  went to the tape already, the last TOC says FAILED; the eject does not run.
- With `tocDir` each TOC is kept in the library once it is on the tape (`TableOfContent.keep()`); a copy that cannot be kept
  is in `messages`, the job is as good as its tape.
- `queue()` refuses: no files, no tape, write protected tape, files larger than the native
  capacity.
- `eject=True` is the only way a WriteJob ejects.

### ReadJob.py

The restore of a whole tape. Two steps, because the operator is asked for the passphrase after
seeing which tape is loaded.

```python
job = ReadJob(td, "/data/restore", tocDir="/var/lib/tbkd/tocs")
job.open()                    # rewind, first TOC, rewind -> its clear text header
job.queue("passphrase")       # TOC_WrongPassphrase: nothing was queued, ask again
job.wait()                    # then job.state: COMPLETED only if every file is IDLE (checksum ok)
```

- `queue()` opens the first TOC and queues `rewind → first TOC → per file: Read (decrypts on the way) →
  Validate → last TOC → rewind`. Nothing is skipped, seeked, or read at the end of the data.
- **The last TOC decides.** It has to agree with the first one (`TableOfContent.differences()`) and to be `COMPLETE`, else the
  job is `FAILED` ("the files in the target must not be trusted"), there is no fallback to a copy.
- Refused up front: the first TOC says `FAILED`, a file exists already in the target, target mount too small, a
  block size in the header that is none. `File.Restore()` keeps every file inside the target directory.
- With `tocDir` both TOCs are kept in the library in clear text after a good restore,
  `<fingerprint>/<stamp>.leading.plain.json` and `.trailing.plain.json`, mode 0600. They contain the keys of every file.
  If that fails the restore is still good, it is in `messages`.
- Not restored: modification time and permissions (the TOC does not record them yet).

### write_folder_to_tape.py

Command line wrapper around one `WriteJob`, from a sprint. It goes away once the REST API can do
the same. The passphrase comes from `TBKD_PASSPHRASE` or is asked for. The tape has to be formatted
(`format_tape.py`), the fingerprint is that of its cartridge memory, without one that of its leading TOC.

```
TBKD_PASSPHRASE=... python3 write_folder_to_tape.py --dir /data/in
```

Options: `--checksum`, `--encryption`, `--threads` (default 4), `--toc-dir`, `--interval` (default 30),
`--eject` (off by default). It always takes the first drive found. While the job runs, every `--interval`
seconds one line of progress and the commands of the entries that run now are printed.

### benchmark_tape.py

Command line wrapper around one `BlockSizeBenchmark`; prints the table and the pick. **Overwrites the
tape from its begin**, never ejects. `--seconds`, `--size`, `--blocksizes 256,384`. It always takes the first drive found.

### read_tape_to_folder.py

Command line wrapper around one `ReadJob`, goes away together with `write_folder_to_tape.py`. Shows
the tape (fingerprint, date, host), then asks for the passphrase (three
tries) or takes `TBKD_PASSPHRASE`. The tape is rewound, never ejected.

```
python3 read_tape_to_folder.py --target /data/restore --toc-dir /data/tocs
```

### logd.py and tbkd-logd.service

A small service that receives log entries and writes them with `Log`, so under systemd they land in the journal in the order they come.
It uses the standard library only. `POST /log` with the fields of a `LogEntry`, `{"domain": "TAPE", "level": "ERROR", "action": "WRITE", ...}` (`domain` and
`action` are needed, level is INFO if left out) answers 204, or 400 with the reason. An entry below the level of its domain (`TBKD_LOG`) is accepted and dropped. It listens on
127.0.0.1 port 5534 and has no login: `--host 0.0.0.0` opens it to the network. The unit starts it from `/opt/rutbs4`.

```
sudo ln -s /opt/rutbs4/tbkd-logd.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now tbkd-logd
curl -X POST http://127.0.0.1:5534/log -d '{"domain": "TAPE", "action": "HELLO"}'
journalctl -u tbkd-logd -o short-iso-precise
```

### tbkd.py and tbkd.service

The backend, the start of the new REST layer: Flask on port 5533 (all addresses, no login). At its start it starts the
scheduler (`Job.Work()`) and the heartbeat of the host, which finds the drives and reserves them while it already answers. Trouble with a drive is part of
the answers and of the log, it does not stop the server; the unit restarts it always (`Restart=always`, no start limit). The paths below `/host` of the old API are ported.

| Path | Answer |
|------|--------|
| `GET /` | greeting: `THIS IS A TBKD BACKEND!` |
| `GET /host` | heartbeat: 200, empty |
| `GET /host/version` | `{"name": "tbkd", "version": "4.0.0", "word": 16384}` |
| `GET /host/status` | the last heartbeat: `timestamp`, `hostname`, `host_uuid` (`/etc/machine-id`), `ip_addr`, `uptime` (s), `cpu_by_core` (percent), `thread_count`, `thread_limit`, `mem` (bytes), `load`, `tape_drives`, `mounts`, `jobs` (per caller), `errors` (how many), `last_response` |
| `GET /host/drives` | the last heartbeat: `timestamp`, `tape_drives` (`TapeDrive._asdict()`), `messages` of the search; 204 if there is no drive |
| `GET /host/mounts` | the last heartbeat: `timestamp`, `mounts` (`Mount`, bytes), without tmpfs, devtmpfs and efivarfs |
| `GET /host/jobs` | the registry by caller, as it is now: `caller`, `state`, `entries` |
| `GET /host/errors` | the error archive: `id`, `caller`, `count`, `first`, `last`, `errors`, `entries` |
| `DELETE /host/errors` and `/host/errors/<id>` | delete all, or one (404 if there is none) |
| `POST /host/threadlimit/<count>` | sets `Job.limit`; 400 if not between 1 and the threads of the host |
| `GET /host/debug` | 418 "No Bugs found"; the place to try something out if `Host.DEBUG` is set |
| `GET /host/log` | list of the log entries of `tbkd`, oldest first; `?after=<number>` only the later ones, 400 if that is no number |
| `/apidocs/` | Swagger UI |

Every request is one entry of the domain `REST` (DEBUG if it only reads, INFO if it changes something, ERROR for a 5xx),
an exception of a request goes there as well. The entries of `logd.py` are in its own process, `/host/log` does not
show them. It needs `flask`, `flasgger` and `psutil`: on Debian the packages `python3-flask`, `python3-flasgger` and
`python3-psutil`, Fedora has no package of Flasgger, there a venv is the way:

```
python3 -m venv ~/.venvs/tbkd && ~/.venvs/tbkd/bin/pip install -r docs/requirements.txt
~/.venvs/tbkd/bin/python tbkd.py
```

The unit starts it from `/opt/rutbs4`, systemd makes `/var/lib/tbkd` for it (`StateDirectory`). The only argument is
`--toc-dir`, the TOC library (default `/var/lib/tbkd/tocs`, made at the start). The drives are reserved while it runs, a
`systemctl stop tbkd` releases them (the unit signals tbkd only, `KillMode=mixed`); after a crash `systemctl restart tbkd` and then `systemctl stop tbkd` do it.

```
sudo apt install python3-flask python3-flasgger python3-psutil
sudo ln -s /opt/rutbs4/tbkd.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now tbkd
curl http://127.0.0.1:5533/host/version
journalctl -u tbkd -o short-iso-precise
```

### rest/rbs_backend.py — archived

Flask REST API (port 5533, Swagger via flasgger) with `/host/...` and `/drive/<alias>/...`
endpoints. Depends on `Host` and `tbk`; not importable. `docs/sequenceDiagrams.md`
describes this API.

---

## Tests

Plain `unittest` in `tests/`, one file per class. Run one with `python3 -m unittest tests.UT_<name>`, all with
`./UnitTest.sh` (from anywhere; `python3 -m unittest discover -s tests -p 'UT_*.py' -t .`). The exit code is != 0 if a test fails.

| File | Covers | Needs |
|------|--------|-------|
| `UT_Version.py` | 16 bit version value | — |
| `UT_Log.py` | `TBKD_LOG` parsed, journal and terminal line, level per domain, a second `setup`, entries sent to a service (and none listening), colours only in a terminal, the kept entries, `LogEntry` as text and as dict | — |
| `UT_Logd.py` | the service on a free port: entry, level of a domain, refused entries, a field cannot fake a line | — |
| `UT_Host.py` | every method of `Host`: its answer, what is kept, status, drives over a fake sysfs, mounts, thread limit; skipped without `flask` and `psutil` | `flask`, `psutil` |
| `UT_Tbkd.py` | the paths, Swagger, the request log, 404 / 405 / 500; skipped without `flask`, `flasgger` and `psutil` | `flask`, `flasgger`, `psutil` |
| `UT_Command.py` | start, wait, timeout, kill, stdout/stderr, hex output, `/proc` io, env, quoting | `ping`, `dd`, `cat` |
| `UT_File.py` | create, touch, remove, size; the phases against a fake tape: derived state, pass-through, tape and back, damaged tape, refusals | `openssl` |
| `UT_Checksum.py` | `File.Validate()`: create and compare, MD5 / SHA256 / SHA512, mismatch | `openssl` |
| `UT_Encryption.py` | key generation, Validate → Encrypt → Decrypt → Validate for all modes, wrong key | `openssl` |
| `UT_AsDict.py` | the `_asdict()` / `__str__()` rule: JSON, snake_case keys, no envelopes, the static classes | — |
| `UT_TapeType.py` | prepared data, detect by density, custom | — |
| `UT_Tape.py` | the tape, what the driver says, what the steps do to it, its JSON; the cartridge memory (with a fake in place of `TD_Ioctl`) | — |
| `UT_CallCommand.py` | a function as a Command: result, exit code, queue, given up, JSON | — |
| `UT_TD_Pool.py` | fake sysfs: two paths of one drive, natural sg order, nothing hidden | — |
| `UT_Job.py` | dependencies, failure propagation, priorities, tape order, runlist abort, `waitFor`, scheduler thread, `prepare`, `Failed()` | — |
| `UT_TapeDrive.py` | the commands of the steps (incl. seeking), derived state, override template, error cleared by the next good step, block sizes, answers of a rewind, the ioctl helper, an unknown tape | — |
| `UT_BlockSizeBenchmark.py` | the pick rule (incl. the warning and the default), the run list on a fake drive, a failing candidate stops nothing | `openssl`, `dd` |
| `UT_ReadJob.py` | key and file restored from the TOC, checksum mismatch, comparison of the two TOCs, no escape from the target, the whole way on a fake tape (the last TOC decides, an empty plain file); **on the real drive** (`TBKD_TEST_TAPE=1`, overwrites the tape from its begin): write, read back, wrong passphrase | `openssl`, a mount point (`/dev/shm` or `TBKD_TEST_MOUNT`) |
| `UT_WriteJob.py` | the whole run list on a fake drive: order, last TOC, eject only on request, a failing file, refused requests, the first TOC without checksums, an unreadable file fails the job, none behind it the tape alone | `openssl`, a mount point (`/dev/shm` or `TBKD_TEST_MOUNT`) |
| `UT_Folder.py` | file collection, recursion and order, odd file names, own key per file, write chain against a fake tape, abort | `openssl` |
| `UT_TableOfContent.py` | header, seal / open round trip, wrong passphrase, the TOC library | `openssl` |

- Fixtures are made at run time in a temporary directory (`tests/fixtures.py`, seeded, so the same bytes every time) and removed after the test class.
- Verified on 2026-11-18: all fourteen test files pass; `UT_ReadJob` also on the real LTO-8.
- Verified on 2026-11-28 (host without a drive): 172 tests, 3 skipped (they need a real drive, `TBKD_TEST_TAPE=1`).

---

## Known issues

Reproduced on 2026-11-16 unless marked "(read)". Most of them are settled by the target
design and disappear with the steps listed in [DESIGN.md](DESIGN.md).

1. **Restore:** modification time and permissions are not restored (not in the TOC), a single
   file cannot be restored on its own yet (the seeking exists), the files are read one after the other.
2. With a regular file as fake tape, each `dd` truncates the file: only the last file
   written remains (the last TOC). Tests without hardware can therefore not read back several files.
3. **No encrypted copy exists and there is no spool**: encryption and decryption are in the pipe to and from `dd`, the TOCs go through the input and output of `dd`.
4. The drive is not asked whether it can take a step; `TapeDrive` only knows its own Job entries.
5. `rest/` (`Host`, `Response`, `rbs_backend.py`) cannot be imported.
6. `docs/sequenceDiagrams.md`, `docs/JOB.MD` and `docs/todo.md`
   describe older designs and no longer match the code.

Changed on 2026-11-19: the first and the last TOC are equivalent. The drive idles until every
checksum is known, then the first TOC (with the checksums) is written; before, the checksums were
only in the last TOC. `Job` got `waitFor`. A failed checksum leaves the tape untouched.
Changed again on 2026-11-29: back to the checksums in the last TOC only, and the largest file first, so the tape starts with the
first file instead of idling through the whole checksum phase (43 minutes on the LTO-8 with 227 files).

Fixed on 2026-11-18 (second part): restoring works, checked on the real LTO-8 (`diff -r` identical).
The old test tape had no last TOC at all (the first test called `writeTOC` a second time and it
returned silently because the tape was not at its begin; that method is gone). It could be restored
with the copy from the TOC directory.

Fixed on 2026-11-18: the job did not do everything (rewind, first and last TOC, rewind and
an optional eject were typed by hand) - `WriteJob` queues the whole run list; `TapeDrive` has only
the four steps; every `__str__` is `indent=2`; the checksum defaults to SHA256; `Folder` settings
are read-only after construction.

Fixed on 2026-11-17: the keys are no longer in plain text on the tape (encrypted TOC body);
there is one way to run a phase (the Job), `File.state` no longer lags behind, and
`Checksum.setType()` after construction works; `TD_Pool` finds drives and treats the
two paths of a dual-cabled drive as one.

Fixed on 2026-11-16: files were written to tape in completion order instead of queue
order; `File.encrypt()` could delete the original before the encryption had started; file
names with spaces or `'` were rejected or broke commands; the key was visible on the
`openssl` command line; `TapeDrive.write()` put the drive into `ERROR`; `Tape` raised
`KeyError` for LTO-11 and newer.
