# Version

`backend/Version.py`: the one version of backend, tape format and cartridge memory.

## Purpose

A tape outlives the program that wrote it. The TOC header and the cartridge memory record which version wrote them,
so the version has to be a single, compact value.

## Design

- One number for everything: backend, TOC format and chip. There is no separate format version.
- Stored as 16 bit: 4 bit major, 4 bit minor, 8 bit bugfix. `4.0.0` is `0x4000`.
- `NAME = "tbkd"` is also the `format` field of a TOC header and the application name in the chip. A TOC whose
  `format` is not `tbkd` is not read (tapes of tbk v3 or of the former name `rutbs` are not supported).

## How it works

| Member | Result |
|--------|--------|
| `text()` | `"4.0.0"` |
| `word()` | `0x4000` (16384) |
| `fromWord(word)` | `"4.0.0"` |
| `_asdict()` | `{"name", "version", "word"}`, the answer of `GET /host/version` |

## Tests

[UT_Version](../tests/UT_Version.md).
