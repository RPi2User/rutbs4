# TableOfContent

`backend/TableOfContent.py`: the table of contents on tape and in the TOC library. `TableOfContent`, `TOC_Header`,
`TOC_State`, `TOC_WrongPassphrase`.

## Purpose

A tape has to describe itself: which tape it is, which files it holds in which order, with which key each file is
encrypted, which checksum it has, and whether the write that made it succeeded. The TOC is that description. It is
written as tape file 0 and again behind the last file.

## Design

- **One JSON document**: `{"header": {...}, "body": ...}`. The header is clear text, so the tape can be identified
  without the passphrase. The body holds the folder with every file, its key and IV, and is encrypted with the
  passphrase of the tape. Key hierarchy: passphrase → TOC body → key and IV of each file.
- **The header never carries key material.** The drive is reduced to vendor, model and serial; the full drive object
  would carry the command it runs, which may contain an IV.
- **The body is the complete objects.** Every file with its checksum and the state of its commands: the TOC is also
  the log of the job. Its size does not matter on tape. Example: [examples/](../examples/).
- **Encrypted body**: `openssl aes-256-ctr -pbkdf2 -a -A` (`body_cipher` in the header), the passphrase in the
  environment, the plain body on stdin, the result one base64 line. JSON cannot hold binary data; base64 is only the
  text form. Nothing plain is written to disk. A wrong passphrase shows as a body that is not JSON.
- **Unencrypted request**: `removeEncryption()` sets `body_cipher` and every file to `NONE` and drops the keys. The
  body is then the JSON object itself; anybody holding the tape can read names, paths and checksums.
- **A tape cannot be changed in place.** Writing at a position ends the recorded data there, so the leading TOC can
  never be completed later. Hence two TOCs with different content:

  | | Leading TOC (tape file 0) | Trailing TOC (behind the last file) |
  |---|---|---|
  | written | before the first file | after the last file, also after a failure |
  | state | `IDLE` | `COMPLETE` or `FAILED` |
  | checksum values | none (the type says which will follow) | all |

  Both describe the same plan; `differences()` lists anything else that differs. The leading TOC does not wait for
  any checksum, so the drive starts with the first file. **The trailing TOC decides** whether a restore can be
  trusted; without it, or if it is not `COMPLETE`, the tape is not valid. The leading TOC identifies the tape and is
  what decides whether a tape is used at all (see [Fingerprint](Fingerprint.md)).
- **`BLANK`** is the state of the single TOC of a formatted tape: an identity and no files. A cancelled write leaves
  the same at the begin of the tape with the state `CANCELLED` ([WriteJob](WriteJob.md)): the tape keeps its
  identity, a restore is refused, a write is not.
- **The TOC library** keeps every TOC that went to a tape:
  `<library>/<fingerprint>/<YYYYMMDD_hhmmss>.<kind>.json`, `kind` = `leading`, `trailing`, `cancelled` (a cancelled
  write), and `.plain` for an opened one (restore). It answers which tape holds a file, and a passphrase can be tried without loading the tape.
  The leading and the trailing TOC of one write share the stamp (`created`), so the library tells a write that was
  stopped: its leading TOC without a trailing one.
  Directory 0700, files 0600, written to `.tmp` and renamed, so the library never holds half a TOC. The fingerprint
  must be a plain name (`[A-Za-z0-9_][A-Za-z0-9._-]*`), because it comes from a tape or a chip. Default library of
  tbkd: `/var/lib/tbkd/tocs`.
- On tape a TOC is written and read in blocks of 64K (`TapeDrive.TOC_BLOCK`), because it is read before its header,
  which names the block size of the files, is known. A reader takes at most 4096 blocks (256 MiB).

## How it works

Header fields: `format` (`tbkd`), `version` (16 bit), `fingerprint`, `state`, `created` (local time), `hostname`,
`thread_count`, `blocksize` (of the files), `drive` (`vendor`, `model`, `serial`), `tape` (`type`,
`native_capacity`), `body_cipher`.

| Member | Effect |
|--------|--------|
| `TOC_Header(drive, threads, fingerprint="")` | a header, random fingerprint unless one is given |
| `TableOfContent(folder, header)` | the TOC of one folder |
| `empty(drive, fingerprint, state)` | a TOC without files, in clear text (`BLANK`, `CANCELLED`); a new fingerprint if none is given |
| `seal(passphrase, checksums=True)` | the document for the tape, kept in `sealed`; `checksums=False` blanks the values (leading TOC) |
| `removeEncryption()` | the plain TOC; only before the first `seal()` |
| `readHeader(text)` | the header, no passphrase; `ValueError` if it is no tbkd TOC |
| `open(text, passphrase)` | header and body as dicts; `TOC_WrongPassphrase` |
| `differences(first, last)` | what two opened TOCs disagree on: header except `state`; folder; per file id, size, paths, checksum type, mode, key, IV; checksum values only if the first has them |
| `keep(library, text, kind)` | stores a TOC in the library, returns the path |
| `fingerprintOf(chip)` | the fingerprint of a cartridge memory if it can name a library directory, else `""` |
| `stopped(library, header)` | what the library knows against the write that made this TOC: its leading TOC without a trailing one, or a `FAILED` trailing one; `""` if nothing, and for a TOC that is not `IDLE` (a `BLANK` or `CANCELLED` one is the only TOC of its tape) |

## Open points

- A slim TOC with only what a restore needs; the current one is often called too verbose. Proposal:
  [research/toc-slim-proposal/](../research/toc-slim-proposal/).
- Body as base64 inside the JSON, or the encrypted bytes behind the header: to be confirmed.
- Whether the medium serial number of the chip (attribute `0x0401`, read-only) should serve as fingerprint.
- A REST path that decrypts a TOC and imports it into the library; then a restore need not write `*.plain.json`.

## Tests

[UT_TableOfContent](../tests/UT_TableOfContent.md); the two TOCs of a job in [UT_WriteJob](../tests/UT_WriteJob.md)
and [UT_ReadJob](../tests/UT_ReadJob.md).
