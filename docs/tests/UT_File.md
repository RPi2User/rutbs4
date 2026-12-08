# UT_File

`tests/UT_File.py` tests [File](../backend/File.md). Needs `openssl`; the tape is a regular file.

| Test | Scenario | Why |
|------|----------|-----|
| `AA_sanity` | id, size, state, the parts of the path | |
| `AB_touch`, `AC_touchFail` | a file is created on request; without the request a missing file raises `FileNotFoundError` | a restore creates its targets, a write never invents a source |
| `AD_Delete` | `remove()` deletes and marks the file `REMOVED` | |
| `AE_ReadSize` | a file that grew is measured again | |
| `BA_stateIsDerived` | the state follows the job entries, nothing is set by hand | |
| `BI_keptAfterTheRegistryForgot` | a checksum made and one failed still count after the registry forgot them; one flushed unfinished says nothing | the next job recycles the entries before anybody read the file |
| `BB_nothingToDoPassesOn` | a phase without work returns `dependsOn` and queues nothing | the chain stays intact |
| `BC_tapeAndBack` | write, read back, checksum matches, per mode | |
| `BD_damagedTape` | a byte changed on tape: `MISMATCH` (plain and CTR) | damage must be noticed |
| `BE_refusals` | a second checksum while one is pending, any phase of a final file: `RuntimeError` | |
| `BF_unknownSize` | a size that cannot be read raises, the file is not taken as empty | an empty plain file has no tape file and would be silently missing |
| `BG_noCopyOriginalStays` | a write leaves the original and makes no copy; the tape holds the ciphertext | no spool |
| `BH_checksumInTheStream` | `Read(checksum=True)` makes the checksum in the pipe; `Validate()` only compares | a restore reads every file once |
