# CartridgeMemory

`backend/CartridgeMemory.py`: the chip in an LTO cartridge (MAM), read and written with READ / WRITE ATTRIBUTE.

## Purpose

The chip can be read without moving the tape. tbkd puts the fingerprint of the tape there, so an operator or a
changer can identify a cartridge, and a fixed fingerprint survives a format.

## Design

- **Optional.** A drive, tape or HBA without a usable chip leaves the fields empty and `error` set; the tape works
  without it, and the chip never turns a tape into a no go (see [Fingerprint](Fingerprint.md)).
- **A step of the drive's queue**, like a rewind: `CallCommand` of `TD_Ioctl.readAttributes` (or write plus read
  back). It never interrupts a `dd` of the same drive. Nothing is read by itself; `TapeDrive` queues the read when it
  finds a tape. The drive shows it in its state (`QUEUED`, `READ_ATTRIBUTES`, `WRITE_ATTRIBUTES`), as it refuses a
  rewind for it; a failure stays here, the drive is not in error for it.
- The fields change only when a step finished successfully; a failed write keeps the old values.
- `known` is true when the chip answered: an empty chip is known, an unreadable one is not.

| Attribute | Format | Length | Content |
|-----------|--------|--------|---------|
| `0x0801` application name | ASCII | 32 | `tbkd` |
| `0x0802` application version | ASCII | 8 | the version word as 4 hex digits |
| `0x0803` user medium text label | text (UTF-8) | 160 | the fingerprint |

## How it works

| Member | Effect |
|--------|--------|
| `CartridgeMemory(device, drive)` | the chip of the tape in that drive; nothing is read |
| `read()` | queues the reading, returns the entry id |
| `format(runlist, fingerprint="")` | queues the writing of name, version and the fingerprint, a **new** one if none is given, then the reading back. [FormatJob](FormatJob.md) gives the one of its TOC |
| `appName`, `version`, `fingerprint`, `error`, `known` | take a finished step over first |
| `parse(data)` | the answer of READ ATTRIBUTE: ASCII and text attributes without padding; binary ones are skipped |

## Research results

- LTO-8 (IBM ULT3580-HH8, SAS): read and write work on both paths; the other attributes of the chip stay as they
  were. A factory new cartridge has empty application attributes.
- LTO-3 behind an Adaptec 39320A (`aic79xx`): unusable. The driver allows CDBs of 12 bytes only, READ and WRITE
  ATTRIBUTE need 16; the kernel refuses them (host status 0x05).
- "Total MBytes written in medium life" (`0x0220`) is no proof that a tape was written: a new cartridge showed 4.

Details: [research/blank-tape.md](../research/blank-tape.md).

## TODO

- Is the fingerprint still in the chip after an eject and a new load? Not verified.
- Store the result of the block size benchmark in the chip (proposal: `0x080B`, application format version,
  `bs=262144`).
- From the API diagrams ([findings](../api.md#findings)): 3, every field takes over on read.

## Tests

[UT_Tape](../tests/UT_Tape.md) (`E` to `J`), [UT_Fingerprint](../tests/UT_Fingerprint.md), [UT_FormatJob](../tests/UT_FormatJob.md).
