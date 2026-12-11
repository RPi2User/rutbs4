# UT_Job

`tests/UT_Job.py` tests [Job](../backend/Job.md) and [ErrorArchive](../backend/ErrorArchive.md).

| Test | Scenario | Why |
|------|----------|-----|
| `AA_Add` | a new entry is registered and ready | |
| `AB_DEP1_1` | a child waits for its parent | the chain of a file: checksum before write |
| `AB_WAITFOR` | a barrier starts when all parents completed, fails if one failed | the checks of a restore wait for the trailing TOC |
| `AC_Chain` | the six steps of a tape write run strictly in order, even with many slots | |
| `AD_Failed` | a failed parent fails the whole rest of the chain, nothing of it starts | no file is written without its checksum |
| `AE_TapePriority` | with one slot, the entry that feeds the tape wins over older work | the drive must not run dry |
| `AF_OnePerDrive` | tape entries ignore the thread limit, but one per drive runs | a drive does one thing at a time |
| `AI_TapeOrder` | a drive runs in the order of `Add()`, even if a later entry is ready first | the tape order is the TOC order |
| `AJ_Runlist` | a failure aborts its runlist, closing steps still run, other runlists are untouched | trailing TOC and rewind after a failure; two drives are independent |
| `AG_FlushDone` | `Flush(killRunning=False)` removes only finished entries | |
| `AH_Work` | the scheduler thread finishes a chain by itself; `Work()` twice makes one thread | |
| `AK_prepare` | `prepare` runs right before the start, never before the parent is done; one that raises fails the entry and the command never runs | the trailing TOC is sealed there, with the results |
| `AL_failed` | `Failed(runlist)` counts failed entries of the runlist, not closing steps, not other runlists | it decides `FAILED` or `COMPLETE` of the trailing TOC |
| `AM_urgent`, `AN_urgent_no_slot` | an urgent entry starts at once, stands alone, lives outside the queue and takes no slot | system commands inside constructors |
| `AO_deadline` | a late urgent entry is `KILLED` by `Run()`, `Get()` and `Refresh()` alike | whoever looks enforces the deadline |
| `AP_urgent_in_prepare` | `Run()` inside a `prepare` hook (under the lock) does not disturb the queue | sealing a TOC uses `openssl` from a hook |
| `AQ_registry_limit` | only the last 200 finished urgent entries are kept; `Flush()` empties | the registry must not grow without end |
| `AR_drive` | a tape entry belongs to its drive, others to their request; registry and flush filter by drive | requests of two drives are told apart |
| `AS_manyEntries` | 3000 files are queued in seconds and a tick is short | queueing was cubic: 400 files took 6 s |
| `AT_abortedRunlist` | an entry added to a runlist that has failed never runs (closing steps excepted) | |
| `AU_killAtExit` | Ctrl+C, SIGTERM and a closed terminal end what a program started | commands have their own process group |
| `AV_startFails` | a command that cannot start fails its entry with the reason, the others go on | out of file descriptors must not stop the scheduler |
| `AW_schedulerSurvives` | an exception in `Refresh()` is kept in `error`, the thread goes on | a dead scheduler would go unnoticed |
| `AX_deadlineOfQueuedWork` | a queued entry past its deadline is `KILLED`, its runlist aborted, the next entry of the drive runs | a hung rewind must not hold the drive's queue |
| `AY_idleDriveIsFedFirst` | a waiting drive gets only what it needs; a running drive holds nothing back | later checksums must not take the disk from the file the drive waits for |
| `AZ_journal`, `BA_urgent_is_debug` | start and end of every entry in the domain `JOB`; urgent ones only with DEBUG | concurrency can be read from the log |
| `BA_newListReplacesTheResultsOfACaller` | results stay until the caller's next list; a running job refuses a new one (`JobBusy`); other callers are untouched; the look of each drive has a caller of its own | two requests for one tape must not interleave |
| `BB_recycleKeepsWhatIsNeeded` | only finished entries go, none that another one waits for | |
| `BC_waitAndRunSurviveRecycling` | `Run()` and `Wait()` get their result while the heartbeat recycles | the heartbeat runs at any time |
| `BD_errorArchive` | a failed list is archived once when it ended; the same failure counts up; deleted by hand | |
| `BE_errorsOfTheHostAndTheLimit` | a failed system command is an error of the poll caller; the archive is limited | a drive that fails every 30 s is one error |
| `BF_then` | `then` runs once after a completed step, never otherwise, and cannot fail it | a TOC copy that fails must not fail the tape |
| `BG_flushCountsWhatRuns` | `Flush()` logs a kill only if something still ran | |
| `BH_flushed` | a kept entry that ended and was forgotten is not `Flushed()`; one removed unfinished is | who keeps an entry must tell a result from one that never comes |
| `BI_cancel` | `Cancel()` ends the entries it is given and no others: a waiting one is `FAILED` and never runs, a running process is killed, a running call is waited for; a kept closing step still runs, without `keep` none does; a kept one that was flushed unfinished ends. What it ended is `ended`, its END a WARNING; no ABORT line for the list | cancel and abort of every job rest on it; an ended step is no failure |
| `BJ_stop` | a `prepare` hook that raises `JobStop` fails its entry with the reason and `ended`; what depends on it does not run, the closing step does; one WARNING with the reason, no ERROR, no ABORT | a write or restore on another tape ends politely |
