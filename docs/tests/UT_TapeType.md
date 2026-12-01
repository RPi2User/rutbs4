# UT_TapeType

`tests/UT_TapeType.py` tests [TapeType](../backend/TapeType.md).

| Test | Scenario | Why |
|------|----------|-----|
| `AA_of` | the prepared data of a type | |
| `AB_detect` | every type is found by its density code; an unknown code is `UNKNOWN` | the drive reports only the code |
| `AC_custom` | an operator's own type | |
| `AD_complete` | every LTO type has capacity and rate; the data is never shared between objects | |
| `AE_asdict` | JSON | |
