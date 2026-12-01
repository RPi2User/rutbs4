# Checksum

`backend/Checksum.py`: the checksum of one file. `Checksum`, `ChecksumType`, `ChecksumState`.

## Purpose

A restore is only good if every file has the bytes it had when it was written. `Checksum` builds the `openssl`
command that makes the checksum, takes its result over and compares it with a known value.

## Design

- `openssl <md5|sha256|sha512> -r`; SHA256 is the default, `NONE` switches the checksum off.
- The checksum is always that of the **plain** bytes: made from the source before it is encrypted, and from the
  decrypted stream when it is restored.
- **Every operation builds a new `Command`.** `Job` keeps finished commands and refuses to queue one object twice,
  and the type can be changed between runs.
- A restore makes the checksum **in the read pipe** (`dd | openssl -d | tee <file> | openssl sha256 -r`) and compares
  it later, when the trailing TOC has delivered the expected value (`inStream()`, `validateLater()`). The file is
  read once. That checks the bytes from the tape, not what the disk made of them.
- `ERROR` is final: a checksum command that failed or printed nothing leaves the object unusable.

## How it works

| Member | Effect |
|--------|--------|
| `create()` | builds the command that makes the checksum; state `CREATE` |
| `validate(target)` | builds the command and compares with `target` when it ends; `SystemError` if `target` is empty |
| `validateLater()` | like `validate()`, the target is set in `validation_target` before the command ends |
| `inStream(cmd)` | the checksum is the output of `cmd`, a read pipe; state `VALIDATE` |
| `program(type)` | `openssl sha256 -r`, the program for a pipe |
| `_status()` | takes the result over: `value`, and `IDLE` or `MISMATCH` (called by `File`) |

`create()`, `validate()` and `inStream()` only act in `IDLE` or `MISMATCH`, and `create()` does nothing for `NONE`.

## TODO

- `_status()` is private by name but is how `File` collects the result; rename it.
- `setType()` only assigns `type`.

## Tests

[UT_Checksum](../tests/UT_Checksum.md); in a restore [UT_File](../tests/UT_File.md) (`BH`) and
[UT_ReadJob](../tests/UT_ReadJob.md).
