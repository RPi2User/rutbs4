# UT_Host

`tests/UT_Host.py` tests [Host](../backend/Host.md). The host gets a pool over a fake sysfs; no test touches a real
drive. Skipped without Flask and psutil.

| Test | Scenario | Why |
|------|----------|-----|
| `AA_version`, `AJ_greeter` | the answer is a `Response`, and it is kept | |
| `AB_asdict` | `__str__` is the JSON of `_asdict()`, for host and response | |
| `AC_log` | the entries as JSON, only those after a number; no number is 400 | |
| `AD_heartbeat_debug` | the heartbeat is 200, empty and not kept; debug is 418 | polled answers must not replace the last one |
| `AE_threadlimit` | 1 to the CPU count; anything else is refused and changes nothing; a change is logged | |
| `AF_status` | the host with its load; the status holds the last answer but is not kept itself | it would grow with every call |
| `AG_no_fingerprint` | without the machine id file the host has no fingerprint and says so | |
| `AH_drives` | 204 without a drive; a drive plugged later is found at the next heartbeat, reserved, and stays the same object | hot-plugged SAS drives |
| `AI_mounts` | the mounts without the in-memory file systems | |
| `AK_driveTrouble` | a failing search, a drive that cannot be set up or described never removes an answer; logged once | the host is online whatever the drives do |
| `AL_snapshot` | status, drives and mounts answer with the last beat; a beat clears what the previous one asked | requests never ask a drive |
| `AM_beats` | the heartbeat runs by itself, survives a failing beat, ends with `stop()` | |
| `AN_jobs_and_errors` | the registry by caller and the error archive; delete one or all | |
| `AO_library` | the start creates the TOC library; if it cannot, the host runs anyway and says so | |
| `AP_shutdown` | what cannot be killed is waited for, the rest is stopped, nothing new starts, every drive is released | a stop must not leave a drive reserved or a closing step running |
| `AQ_shutdownGivesUp` | a call that never returns does not hold the stop; a drive that cannot be released is logged, the others are released | systemd kills after 180 s |
| `AR_releaseABusyDrive` | a busy drive is asked again until it is free; another refusal ends the waiting | a drive empties its buffer after an aborted `dd` |
| `AS_oneDrive` | a drive is found by its index, before the first heartbeat too; it is described as it is now (a queued step shows), unlike the snapshot; another index is 404; when a drive is gone the next keeps its index, the gone one is 404 and `null` in the list | an index that moves would send a request to another drive |
| `AT_steps` | rewind, eject and load in every tape state: allowed ones are queued and answered with 202 at once, the others are 409 with the reason and queue nothing (load on a loaded tape); the drive is asked right before, not while it has orders | the heartbeat's look can be 30 s old; a step would wait behind the running job, long after the operator asked |
| `AU_reservation` | release and reserve answer 200 and switch the heartbeat's reserving off and on; a refusal is 409 with the reason; while the drive has orders it is not asked | a question between two `dd` makes the next one fail |
| `AV_planned` | a path that is described but not built is 501 and queues nothing; 404 for an unknown drive | Swagger shows the whole API of a drive before it is built |
| `AW_takenOver` | an eject that finished between two beats, with nobody looking at the drive, is forgotten by the registry before the beat; the drive takes it over all the same (`NO_TAPE`, `EJECT COMPLETED` in the log) | the result of a step was lost, measured on the LTO-3 and LTO-8; it must not depend on who clears the registry first |
| `AX_toc` | `job` is 204 before a request; `toc` is 409 without a tape, while the drive has orders and while its job runs, and queues nothing, but not for a job of the host; else 202 at once, a list of the drive (rewind, read, rewind, check). `job` shows it `RUNNING`, then `OPEN` with the header; the same after the registry forgot the entries; a tape without a TOC is `FAILED` with the reason and no error in the archive | a restore asks for the passphrase after the operator saw which tape it is; the answer must not vanish with the registry |
| `AY_ordersAreTheState` | a chip read queued for the drive: one drive says `QUEUED`, and a rewind is refused for its orders | the drive said `IDLE` while it refused |
| `AZ_write` | `write` is 400 for a wrong body, an unknown encryption or checksum, a mode without a passphrase, `NONE` with one, a source that cannot be scanned; 409 without a look of this tape (also for a tape the drive found since), after a failed one (with its reason), while a job of the tape runs; none of it queues anything. Else 202 at once, a job of the tape with the fingerprint of the look; `job` shows it `RUNNING` with source and fingerprint, AES256CBC and SHA256 for a passphrase alone, then `COMPLETED`; the trailing TOC carries the fingerprint; the next write needs a new look; without a passphrase and with `checksum: none` the tape is plain and unchecked | the request must not wait for the drive, a tape must not get the fingerprint of another one, and a weak CPU may skip encryption and checksum |
| `BA_heartbeatLooks` | the heartbeat reads the TOC of a new tape by itself, a list of the drive, once per tape however it went (`FAILED` is not read again); not without a tape, not for a released drive, not while the drive has orders. The drive shows it (`toc`), in the snapshot and as it is now, `null` for another tape. A write needs no `toc`, drops the look and the heartbeat looks again after it, at what the write left | the tape is known when a client asks, and a tape without a TOC is not rewound every 30 s |
| `BB_restore` | `restore` is 400 for a wrong body, an encrypted tape without a passphrase, a plain one with one, a wrong passphrase; 409 without a look of this tape and for a file in the target; none of it queues anything. Else 202 at once, the job of the tape; `job` shows it with target and `validate`, then `COMPLETED` with the files as they were written; the look stays `OPEN`, so a second restore needs no new look; `validate: false` is taken and said | the operator gives a target and a passphrase, the rest is in the TOC; a wrong passphrase is asked again, nothing is touched |
