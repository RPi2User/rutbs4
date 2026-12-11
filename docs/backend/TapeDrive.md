# TapeDrive

`backend/TapeDrive.py`: one tape drive and its steps in the job queue. `TapeDrive`, `TD_State`.

## Purpose

Every job talks to a drive through this class. It turns "rewind", "write this file", "read the next tape file" into
job entries under the id of the drive, asks the drive what it holds, reserves it, and derives the state of drive and
tape from the entries.

## Design

- **A drive does a few things, each one a job step** that returns its entry id: `Rewind()`, `Eject()`, `Load()`
  (ioctls, see [TD_Ioctl](TD_Ioctl.md)), `Write()` and `Read()` (one tape file with `dd`), `WriteRandom()` (test data
  for the benchmark). Every step takes `runlist`, `dependsOn`, `always`, `prepare`, `then` (see [Job](Job.md)).
  Positioning other than rewind does not exist: a tape is read from its begin to its end.
- **`id` is the wwid** (else the device path). Both paths of a dual-ported drive have the same id and so one queue;
  the first path is used.
- **The state is what the queue holds for the drive** (`Job.Orders(id)`), whoever queued it: the running entry
  (`REWIND`, `WRITE`, ..., `READ_ATTRIBUTES` and `WRITE_ATTRIBUTES` for the chip, see
  [CartridgeMemory](CartridgeMemory.md)), else `QUEUED` while an entry waits, else `IDLE` or the failure of its last
  finished step (`ERROR`, or for rewind, eject and load `NO_TAPE`, `BUSY`, `NOT_READY`, `UNLOADED`, `RESERVED`).
  `Job.Occupied()` sees the same entries, so a drive that refuses for its orders never says `IDLE`. The next good step
  clears a failure, and so does another tape: what a step found belongs to the tape it found it with. A failed chip
  step is the chip's error, not the drive's.
- **The drive keeps its steps until it has taken them over** (`entries`, the step and its `Entry`): what a finished
  step did to the tape (a rewind puts it at its begin, an eject takes it away) and how it failed, each once and in
  order. The registry may forget a finished entry before anybody looked (the heartbeat clears what the host asked, a
  new job list what the last one did); the result is not lost. A step that was flushed unfinished is dropped. A step
  that never ran (its job failed or was ended before) says nothing about the drive: no `FAILED` in the log, no state.
  Nor does one that a request ended while it ran (`Entry.ended`); only the tape is no longer known to be at its begin.
- **Nobody asks a drive that has orders.** `st` allows one open at a time; a question between two `dd` of a job
  would make the next one fail with EBUSY. Questions run as urgent calls with a 2 s deadline (`ASK_TIMEOUT`), so a
  hung drive cannot hang the caller; what is known stays.
- **Every job rewinds first.** `dd` opens the device blocking and waits two minutes for a tape if there is none
  (123 s measured); a rewind answers at once.
- **`dd` rules learned on the drives:**
  - A read never uses `iflag=fullblock`: after a short last block it reads on behind the file mark (one `dd` once
    returned a TOC and 15 files as one piece). A write from a pipe needs it, or short reads become short tape blocks.
  - A read needs a buffer at least as big as the block that was written (smaller: ENOMEM) and not bigger than the
    HBA allows (`aic79xx`: 4M works, 8M is EBUSY). So a TOC is always written and read in 64K blocks (`TOC_BLOCK`),
    and a file is read with the block size from the TOC header.
  - Nothing reads at the end of the data; it latches the driver. A reader knows from the TOC how many files follow.
  - A write uses `conv=nocreat`: with the drive gone, `dd` would create a regular file `/dev/nstX` in memory.
  - `LC_ALL=C`, so the messages of `dd` can be recognised.
  - A pipe runs in `bash -o pipefail`: the exit code of a pipe is that of its last program, and a failing `openssl`
    must not look like a good write.
- **Default block size 128K** (see [BlockSizeBenchmark](BlockSizeBenchmark.md)); it goes into the TOC header.
- **Whoever starts tbkd owns the drives.** `TD_Pool` creates the drive with `reserve=True`, before the tape is asked
  (asking queues the read of the chip, and a drive with an order is not asked). The heartbeat (`poll()`) reserves a
  drive again that nobody holds, unless the operator released it.

## How it works

| Step | Command |
|------|---------|
| `Rewind()` / `Eject()` / `Load()` | `CallCommand(TD_Ioctl.rewind, nst)`; expected 90 / 20 / 15 s, deadline 10 / 10 / 5 min |
| `Write(source, size, blocksize, through)` | `dd if=<source> of=<nst> iflag=fullblock conv=nocreat status=none bs=<bs>`; with `through` `openssl ... < source \| dd ...`; without `source` the standard input is fed by a `prepare` hook (a TOC) |
| `Read(target, size, count, blocksize, through, checksum)` | `dd if=<nst> status=none bs=<bs \| 64K> [count=N]`, into `target`, through `openssl -d`, and with `checksum` `\| tee target \| openssl sha256 -r`; without `target` the output is the result (`Text(entry)`) |
| `WriteRandom(size, blocksize)` | `openssl enc -aes-128-ctr ... < /dev/zero \| dd of=<nst> ... status=progress bs=<n> count=<m>` |

| Other members | |
|---------------|---|
| `TapeDrive(path, generic_path, blocksize="128K", paths, wwid, reserve)` | asks vendor and model (sysfs), serial, reservation and tape |
| `tape` | the current [Tape](Tape.md); finished steps are taken over first |
| `state` | a `TD_State`, see above; finished steps are taken over first |
| `refreshTape(reread)` | asks the driver what is in the drive and queues the read of the chip; `reread=False` keeps a tape that looks the same |
| `poll()` | the heartbeat of an idle drive: serial if unknown, reservation, tape |
| `requireTape()` | before a job: `ValueError` with the reason if there is no usable tape |
| `reserve()`, `release()`, `released` | the reservation; `release()` also stops `poll()` from reserving again and the heartbeat from reading the TOC ([Host](Host.md)) |
| `tapeOverride(tape)` | the operator says what is in the drive, until it is ejected |
| `blockBytes("256K")` | validates a block size (it comes from a clear text header): `\d{1,9}[KM]?`, not 0 |

The log domain is `TAPE`: what the operator asked (rewind, eject, load queued; INFO), what failed (ERROR with the last
line of the call, for SCSI the sense), reservations, tape changes; the detail is DEBUG.

## TODO

- **Drive state machine.** Ask the drive before every step whether it can take it, instead of relying on the own
  entries. The rewind, eject and load an operator asks through the API do ([Host](Host.md)), the steps of a job not
  yet. Open: which query shows reliably that the drive is busy on its other path (TEST UNIT READY, reservation).
- **A tape without space left.** If a write ends with "No space left on device", write a `FAILED` TOC with an empty
  body to the begin of the tape, rewind, eject and report: nobody may assume files 1..n-1 were written. Whether `dd`
  says exactly that at the end of a real tape is not verified.
- After a hardware fault the drive is `NOT_READY`, and a job is refused with "loading or unloading", which is misleading.
- Not tried: a rewind from the end of a full LTO-8 tape; what is left of a reservation after a power cycle.
- After an eject the drive says `NO_TAPE` until it is asked again, although the cartridge is still in (`UNLOADED`):
  `_takeOver()` sets an empty `Tape()`.
- A failed step leaves the drive `ERROR` with an empty `error`; the reason is only in `command.stderr`.
- `EXPECTED_MS` of a rewind (90 s) is too long for a tape with little on it: the progress ends at about 0.4.
- From the API diagrams ([findings](../api.md#findings)): 1, the asks hold `Job.lock`; 3, `state` and `tape` refresh
  on every read (each refresh walks the queue once for the orders); 7, `RESERVED` is never reached by a step.

## Tests

[UT_TapeDrive](../tests/UT_TapeDrive.md); `FakeTapeDrive` in [tests/fixtures.py](../tests/fixtures.md) is the drive of
every other test.
