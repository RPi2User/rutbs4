# UT_Logd

`tests/UT_Logd.py` tests [logd.py](../logd.md) on a free port.

| Test | Scenario | Why |
|------|----------|-----|
| `AA_entry` | an entry becomes a line of its domain, INFO by default | |
| `AB_level_of_domain` | below the level of its domain it is accepted and dropped | |
| `AC_refused` | bad entries and a wrong path are 400 or 404 with the reason and write nothing | |
| `AD_injection` | a field cannot make a line of its own with its own priority | the service listens on the network if asked to |
| `AE_job` | the fields of a job step give the same lines as in the sending program | |
