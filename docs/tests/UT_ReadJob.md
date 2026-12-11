# UT_ReadJob

`tests/UT_ReadJob.py` tests [ReadJob](../backend/ReadJob.md) and the restore side of `File` and `TableOfContent`.
`FakeTape` keeps one file per tape file, in queue order since the last rewind. Needs `openssl`.

| Test | Scenario | Why |
|------|----------|-----|
| `A_keyFromTheToc` | a key read back from a TOC is the same key | |
| `AB_keyIsNoCommand` | a key or IV that is no hex is refused before anything is created | a prepared tape must not run commands |
| `B_restoreFromEntry`, `BB_restorePlainEntry` | a file rebuilt from its TOC entry decrypts and validates; a wrong checksum is `MISMATCH` | |
| `C_differences` | what the comparison of two TOCs reports | |
| `D_staysInTheTarget` | a relative path that leaves the target is refused | path traversal from a tape |
| `DA_wholeWay` | a good tape: files identical, nothing skipped, nothing read behind the trailing TOC, no second read for the checksum, both opened TOCs in the library; `steps` are the entries of the restore | |
| `DB_lastTocDecides` | trailing TOC missing, damaged, disagreeing or `FAILED`: the job fails | the trailing TOC decides |
| `DC_missingFile` | the reason names the step that failed, not one that only followed | |
| `DD_firstTocSaysFailed` | a leading TOC that says `FAILED` or `CANCELLED` is refused up front, nothing is made; the look stays `OPEN` | a cancelled write hides its files behind its TOC |
| `DF_wrongPassphraseAndBlocksize` | a wrong passphrase leaves the job `OPEN` to try again; a block size like `1K; touch ...` is refused; nothing is created | the header is clear text |
| `DG_emptyPlainFile` | an empty plain file has no tape file and is restored empty | |
| `DG_noCopyIsNoFailure` | a library that cannot be written costs only the copies | |
| `DI_look` | the look is queued and answers at once (`RUNNING`, then `OPEN` with the header, its four `steps`, the check waiting for the read and the rewind); it keeps all of it when the registry forgets the entries; it looks once; no restore without a target; a tape file that is no TOC and a tape without one are `FAILED` with the reason; a first block larger than 64K (dd: "Cannot allocate memory") is said as a tape file that is no TOC | tbkd answers `toc` at once and shows the job later |
| `DJ_afterTheLook` | a restore starts from a look that is done and reads the first TOC only to get past it; the look stays `OPEN` for a second one. `validate=False` makes no checksum and misses a damaged file, as asked, and says so; with it the same damage is a `MISMATCH`. A look without a TOC starts no restore | the REST paths continue the look of the drive; a request may skip the checksums |
| `DK_cancel` | a cancel during the second file: the first file stays, `UNCHECKED`, the others are removed; the rewind and the close run; the job is `CANCELLED` with its message; a job that does not run is refused | the target holds only what was read to its end |
| `DL_abort` | an abort during the second file: no closing step runs, the target is left as it is; `ABORTED` with its message | the emergency stop does nothing more |
| `DM_cancelTheLook` | a cancel during the first rewind of a look: the read of the TOC never runs, the closing rewind and check do; `CANCELLED`, its message says why there is no TOC | a look ended half way is no look a write can use |
| `DN_refusedLeavesNothing` | a restore refused after its target files were made (another job of the tape, the third file cannot be made) leaves no file in the target and queues nothing | the target held empty files of a restore that never ran |
| `DO_stoppedWrite` | a stopped write the library knows: the look says the tape is not valid and stays `OPEN`, the restore is refused before anything is made; one it does not know (the second file ends half way) fails there with "Reading ... stopped after n of size bytes" | a restore of an aborted write ran to the end and said only "bad decrypt" |
| `DP_swappedTape` | the leading TOC changed between the look and the restore: no file is read, the job is `REFUSED` with one message, the tape is not the one the look read, the target holds no file, the drive asks again | a tape swapped between two heartbeats looks the same to the drive |
| `DH_checksumsComeFromTheLastToc` | the values come from the trailing TOC; a wrong one is `MISMATCH`, a missing one refuses the tape | |
| `E_realDriveRoundTrip` | **real drive**: write a folder, read it back, identical files, tape rewound, not ejected | the only end-to-end test on hardware |
| `F_wrongPassphraseQueuesNothing` | **real drive**: a wrong passphrase queues nothing | |

`E` and `F` run only with `TBKD_TEST_TAPE=1` and **overwrite the tape in the first drive from its begin**.
