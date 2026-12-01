# UT_Checksum

`tests/UT_Checksum.py` tests [Checksum](../backend/Checksum.md) through `File.Validate()`. Needs `openssl`; the
expected values are made by Python (`hashlib`).

| Test | Scenario | Why |
|------|----------|-----|
| `A`..`C_create_*` | a new checksum, MD5, SHA256, SHA512 | every supported type |
| `D`..`F_validate_*` | compared with the stored value: match | the check after a restore |
| `G`..`I_valSpoil_*` | compared with a spoiled value: `MISMATCH`, and the value made is still the right one | a damaged file must be reported, not hidden |
| `J_changeTypeAfterConstruction` | the type changed after the file was made is the one used | the command was once built in the constructor |
