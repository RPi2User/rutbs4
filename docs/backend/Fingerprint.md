# Fingerprint

`backend/Fingerprint.py`: the identity of a tape, and the format that gives it one.

## Purpose

Before a tape is read or written, tbkd must know which tape it is and whether it is one of its own. The fingerprint
(a UUID) names the tape: it is the caller of its jobs, the directory of its TOCs in the library, and what an operator
or a changer checks. `Fingerprint` reads it and writes it.

## Design

- **The leading TOC alone decides whether a tape is used**, to read or to write. It is the copy on the checked path
  (a `dd` with exit code). Without a cleanly read one, the tape is refused with the reason, for example
  `Cannot read the first TOC: dd: error reading '/dev/nst0': Input/output error. Change the tape, or format it`.
  The same refusal comes for a blank tape, a tape of somebody else and a tape that cannot be read.
- **The backend never formats on its own.** A format destroys what is on the tape; whoever asks for it has decided.
  The REST path asks for no confirmation ([Host](Host.md) `format`): a client asks the operator.
- **The cartridge memory is optional and never a no go**: not unreadable, not empty, not holding another fingerprint,
  not refusing a write. Some drives reach the chip, others do not (see [CartridgeMemory](CartridgeMemory.md)).
- **A chip that carries a fingerprint wins.** Every TOC written from then on gets it. A tape formatted where the chip
  could not be read may carry another fingerprint in its TOC; a restore says so, the next write corrects it.
- **A random fingerprint is made only by a format that finds none in the chip.** An empty chip gets it too, after
  the TOC is on the tape; a chip that holds something is never overwritten. A write never makes a fingerprint.
- **A format writes a `BLANK` TOC** (no files, plain) at the begin of the tape. Writing at the begin ends the recorded
  data there: everything behind it is gone. The block size benchmark destroys the leading TOC as well, so a tape
  needs a format after it.

## How it works

| Member | Effect |
|--------|--------|
| `of(drive)` | reads the leading TOC (`ReadJob.open()`), returns the fingerprint of the chip, else that of the TOC (the job's `fingerprint`); `ValueError` with the reason; `JobBusy` while another look of the drive runs |
| `format(drive, tocDir="")` | a [FormatJob](FormatJob.md), waited for: refuses a missing or write protected tape (`ValueError`); writes the `BLANK` TOC with the fingerprint of the chip or a new one (rewind, write, rewind, as a job of the drive); gives an empty chip that fingerprint; keeps the TOC in the library; returns the fingerprint. `RuntimeError` with the reason if the TOC could not be written |

## Research results

A tape that holds no recorded data cannot be read with `dd` (`Input/output error`): the drive answers BLANK CHECK.
This is the normal state of a new or erased cartridge, not a defect. Any write ends it.
[research/blank-tape.md](../research/blank-tape.md).

## TODO

- The format should include the block size benchmark and record its result ([BlockSizeBenchmark](BlockSizeBenchmark.md)).

## Tests

[UT_Fingerprint](../tests/UT_Fingerprint.md).
