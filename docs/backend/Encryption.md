# Encryption

`backend/Encryption.py`: how a file is encrypted. `Encryption`, `Key`, `KeyLength`, `E_Mode`.

## Purpose

Every file on tape is encrypted with a key of its own. `Key` makes and validates that key, `Encryption` holds key and
mode and gives the `openssl` program that sits in the pipe to and from the tape.

## Design

- **One random key and IV per file** (`secrets.token_hex`; 32 bytes by default, 16 with `KeyLength.short`; the IV
  is 16 bytes). A key that becomes known exposes one file only. All keys are protected by the passphrase of the tape,
  which encrypts the TOC body that holds them.
- **No encrypted copy exists.** `Encryption` builds no command and no file; it returns a filter:
  `openssl ... < file | dd of=/dev/nstX` on the way to tape, `dd if=/dev/nstX | openssl ... -d > file` back.
- `openssl aes-{128,256}-{cbc,ctr} -pbkdf2 -iv <iv> -pass env:TBKD_KEY`. The file key is used as a passphrase:
  openssl derives the AES key from it with PBKDF2 and a random salt (the stream starts with `Salted__`), the IV is
  given explicitly. So `KeyLength` need not match the AES mode. Changing this would change the format on tape.
- **The key goes through the environment**, never the command line (`ps` shows the IV, which is not secret).
- **A key read from a TOC must be hex digits of the right length** (`ValueError` otherwise). It comes from a tape
  and ends up in a command line: a prepared tape must not be able to run commands on the restoring host.
- All modes stay available, so old tapes stay readable. Files default to `AES256CBC`, the TOC body to `AES256CTR`.
- With a wrong key, CBC fails (`bad decrypt`) and CTR produces garbage that the checksum catches.

## How it works

| Member | Result |
|--------|--------|
| `Key()` | a new random key and IV |
| `Key(length, value, iv)` | a key from a TOC, validated |
| `Key(empty=True)` | no key, for `E_Mode.NONE` |
| `Encryption(key, mode).filter(decrypt)` | the `openssl` program for the pipe; `""` for `NONE` |
| `Encryption.env` | `{"TBKD_KEY": key}`, the environment of that pipe; `{}` for `NONE` |
| `Encryption.MODE_CMD` | the `openssl` command per mode, also used for the TOC body |

## Tests

[UT_Encryption](../tests/UT_Encryption.md); keys from a TOC in [UT_ReadJob](../tests/UT_ReadJob.md) (`A`, `AB`).
