# UT_Tbkd

`tests/UT_Tbkd.py` tests [tbkd.py](../tbkd.md) through the Flask test client. Skipped without Flask, Flasgger and psutil.

| Test | Scenario | Why |
|------|----------|-----|
| `AA_version` | the version; a read is a DEBUG entry only | reads are frequent and say little |
| `AB_swagger` | Swagger describes exactly these paths | the API description is generated from the routes |
| `AC_refused` | unknown path 404, wrong method 405 (an INFO entry, it wants to change something) | |
| `AD_error` | an exception is a 500, entry and traceback are errors of the domain `REST` | |
| `AE_log` | what was logged can be read, with `after` only what is new | |
| `AF_paths` | every path answers with the status the `Host` gives | the routes only hand on |
| `AG_arguments` | `--toc-dir` is the only argument; default `/var/lib/tbkd/tocs` | |
| `AH_stop` | however the server ends, also by the `SystemExit` of a SIGTERM, the host shuts down | the drives must be released |
| `AI_drive` | every path of a drive reaches the `Host` with the index of the drive: describe, rewind (and 409 behind it), load (409 on a loaded tape), release, reserve, job (204 before a request), toc (409 for an unloaded cartridge, 202, then job shows it); write and restore get their body (400 without JSON or source, 409 behind the running toc); format is 409 behind it; benchmark gets its body (400 without JSON, for `seconds` as text; without a body the defaults, 409 behind the toc); cancel ends the toc, the job is `CANCELLED`, an abort after it is 409; a name instead of the index is no path | the routes only hand on |
