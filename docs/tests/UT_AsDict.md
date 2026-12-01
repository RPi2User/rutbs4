# UT_AsDict

`tests/UT_AsDict.py` checks the convention of [README](../README.md#conventions) on every class.

| Test | Scenario | Why |
|------|----------|-----|
| `A_staticClasses` | `Job` and `Version` have a static `_asdict()` | |
| `B_theObjects` | every object: `__str__` is the JSON of `_asdict()` with `indent=2`, keys are snake_case, no envelope | JSON is the interface of the API and the format of the TOC |
| `C_mount` | the same for `Mount`, on the mount `TBKD_TEST_MOUNT` (default `/dev/shm`) | |
