# TapeType

`backend/TapeType.py`: what a kind of tape is. `TapeType`, `E_TapeType`.

## Purpose

A write is refused if the files do not fit, and the block size benchmark measures against the ideal transfer rate.
Both need capacity and rate of the cartridge, which follow from its LTO generation.

## Design

- **The generation comes from the SCSI density code** that the driver reports (`MTIOCGET`). It is standardised; the
  medium type of MODE SENSE is not and differs between vendors.
- A tape whose code is unknown is `UNKNOWN` (capacity and rate 0). That is never a reason to refuse a job; the
  capacity check is then skipped. The operator may describe it with a `CUSTOM` type.
- Every call returns a new object; the prepared data is never shared.

## How it works

| Type | Native capacity | Native rate | Density code |
|------|-----------------|-------------|--------------|
| `LTO_1` | 100 GB | 15 MB/s | 0x40 |
| `LTO_2` | 200 GB | 40 MB/s | 0x42 |
| `LTO_3` | 300 GB | 80 MB/s | 0x44 (verified) |
| `LTO_4` | 800 GB | 120 MB/s | 0x46 |
| `LTO_5` | 1.5 TB | 140 MB/s | 0x58 |
| `LTO_6` | 2.5 TB | 160 MB/s | 0x5A |
| `LTO_7` | 6 TB | 300 MB/s | 0x5C |
| `LTO_7_M8` | 9 TB | 300 MB/s | 0x5D (an LTO-8 cartridge written in LTO-7 density) |
| `LTO_8` | 12 TB | 360 MB/s | 0x5E (verified) |
| `LTO_9` | 18 TB | 400 MB/s | 0x60 |
| `LTO_10` | 30 TB | 400 MB/s | none yet |

Values are decimal and uncompressed; codes not marked "verified" are taken from the specification.
`of(type)` returns the prepared data, `detect(density)` the type of a code, `custom(capacity, rate)` an operator's
own. LTO-11 and newer are `UNKNOWN`.

## Tests

[UT_TapeType](../tests/UT_TapeType.md).
