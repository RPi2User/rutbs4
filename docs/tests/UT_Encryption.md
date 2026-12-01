# UT_Encryption

`tests/UT_Encryption.py` tests [Encryption](../backend/Encryption.md). Needs `openssl`. The tape is a regular file;
the original is never touched and no encrypted copy is made.

| Test | Scenario | Why |
|------|----------|-----|
| `AA_keygen_short`, `AB_keygen_medium` | key lengths 16 and 32 bytes | |
| `AC_keygen_hex_and_new_every_time` | hex digits of the right length, a new pair every time | one key per file |
| `BA`..`BD` | per mode: checksum, write encrypted in the pipe, read decrypted in the pipe, checksum matches | the real path of a file |
| `BE_none` | `NONE`: no program, no key, the plain round trip | unencrypted requests |
| `BF_filter` | the exact `openssl` program; the key only in the environment | the key must not be visible in `ps` |
| `CA_ALL_MEDIUM` | the round trip for every mode | old tapes stay readable |
| `DA_wrongKeyCTR`, `DB_wrongKeyCBC` | a wrong key: CTR gives a checksum mismatch, CBC fails | both are caught, in different ways |
