# UT_Tape

`tests/UT_Tape.py` tests [Tape](../backend/Tape.md) and [CartridgeMemory](../backend/CartridgeMemory.md). The chip is a
fake in place of `TD_Ioctl` (`FakeChip`), except in `JA`.

| Test | Scenario | Why |
|------|----------|-----|
| `AA_sanity`, `AB_WriteProtect`, `AC_Custom` | an LTO-3, a write protected LTO-8, a custom tape | |
| `AD_UnknownType` | an unknown tape is usable; no tape is something else | `UNKNOWN` never refuses a job |
| `AE_asdict` | JSON, the type inside | |
| `AF_ofTheDriver` | `Tape.of()` follows the driver; the sense only tells an empty drive from an unloaded one | |
| `AG_whatHappened` | only a rewind says begin of tape; only a refusal says no | the position is kept in software |
| `EA_ParseAnswer` | ASCII and text attributes lose their padding; binary and the drive's own are skipped | |
| `EB_NothingIsAskedByItself` | making a tape reads no chip | a read is a step of the drive's queue |
| `FA_EmptyAndCutOff` | a chip without our attributes gives empty fields; a cut-off answer is an error | no wrong fingerprint from half an answer |
| `GA_Read` | reading is a queued step; a failing one (HBA refuses) leaves the fields empty | the `aic79xx` case |
| `HA_Format` | `format()` writes name, version and a new fingerprint; the fields follow the finished write | |
| `IA_FormatFails` | a failed write keeps the old values and says why | |
| `JA_RealDrive` | reads the chip of the first drive, writes nothing; an answer and an error are both results. Only with `TBKD_TEST_TAPE=1` | the only check against a real chip |
