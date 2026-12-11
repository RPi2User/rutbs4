# Tape

`backend/Tape.py`: the cartridge in a drive and what happened to it. `Tape`, `E_Tape`.

## Purpose

A job must know whether there is a tape, whether it may be written, and whether it is at its begin. A drive tells
little about that, so the state is kept in software: the steps of the drive tell the tape what they did.

## Design

- **Only a rewind says "begin of tape".** After a load the driver is unsure (measured), after a read or write the
  tape is somewhere.
- **The driver's answer is a hint.** A drive that is neither online nor empty is not ready: it loads or unloads, or has a fault; the sense of
  TEST UNIT READY tells "really empty" and "cartridge in, not loaded" apart where the drive gives one.
- **`UNKNOWN` is not a refusal.** A drive that does not answer (busy, hung, no real drive) leaves the tape
  `UNKNOWN`; the next good rewind makes it `ONLINE`.

## How it works

| State | Meaning | Job |
|-------|---------|-----|
| `NO_TAPE` | no cartridge | refused: "No tape in the drive" |
| `NOT_READY` | the drive loads or unloads, or has a fault | refused: "The drive is not ready: loading or unloading a tape, or a fault" |
| `UNLOADED` | a cartridge is in, but unloaded (after an eject); `TapeDrive.Load()` brings it back | refused |
| `UNKNOWN` | the drive did not say | accepted |
| `ONLINE` | ready | accepted |
| `WRITE_PROTECT` | ready, write protected | write, format and benchmark refuse it; restore works |

| Member | Effect |
|--------|--------|
| `Tape()` | no tape; `Tape(type, write_protect)` a tape |
| `Tape.of(status, sense)` | the tape the driver describes (`TD_Ioctl.status()`, `TD_Ioctl.explain()`) |
| `rewound()`, `loaded()`, `moved()` | what a finished step did |
| `refusal()` | why a job cannot start, `""` if it can |
| `override` | the operator described the tape (`TapeDrive.tapeOverride()`); it is not asked again until an eject |
| `cartridgeMemory` | the chip, see [CartridgeMemory](CartridgeMemory.md); a new tape reads nothing by itself |

## TODO

- `blocksize` is always `128K` and never read; the block size of a write is that of the `TapeDrive`. Remove it, or
  make it the result of the benchmark.

## Tests

[UT_Tape](../tests/UT_Tape.md) (`A`); the transitions through drive steps in [UT_TapeDrive](../tests/UT_TapeDrive.md).
