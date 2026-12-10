# UT_WriteJob

`tests/UT_WriteJob.py` tests [WriteJob](../backend/WriteJob.md) on a fake drive whose rewind and eject leave a trace.
The fake tape is truncated by every write, so only the last tape file (the trailing TOC) is left to check. Needs
`openssl`.

| Test | Scenario | Why |
|------|----------|-----|
| `A_wholeRunList` | rewind, TOC, files, TOC, rewind in this order; the trailing TOC is `COMPLETE` with the results | |
| `B_ejectOnlyOnRequest` | no eject unless asked | an eject needs a person at the drive |
| `C_failedFileAbortsButClosesTheTape` | a file fails after the leading TOC: no further file, trailing TOC `FAILED`, rewind runs, no eject | the tape documents its own failure |
| `D_refusedUpFront` | no files, no tape, write protected, too big: refused before anything is queued | |
| `E_firstTocWaitsForNoChecksum` | the leading TOC has no checksums and does not wait for them; the trailing has them; largest file first | the drive starts with the first file |
| `F_unreadableFileFailsTheTape` | a file that cannot be read: the job fails, nothing is written behind it | |
| `G_passphraseRules` | no passphrase needs `unencrypted=True`, which excludes a passphrase | encryption is the default |
| `H_unencrypted` | plain files on the tape, a plain TOC without keys | |
| `I_noEncryptedCopy` | no copy and no other file anywhere, whatever the number of files | |
| `J_fingerprintFromTheLeadingToc` | the fingerprint is that of the leading TOC; without a readable one nothing is written; one handed in from a look that is done is taken without reading the tape | the REST path `write` follows `toc` and does not wait for the drive |
| `K_noCopyIsNoFailure` | a library that cannot be written costs only the copies; the job is good and says what is missing | |
| `L_noCopyOfWhatIsNotOnTheTape` | a leading TOC that failed is not put into the library | the library holds only what is on a tape |
| `M_everyFileIsInTheTOC` | an independent walk of the source finds every file in the TOC on tape, once, with its size, and nothing else | all or nothing |
| `N_keptAfterTheRegistryForgot` | a failed write: the job stays `FAILED` and its files keep their states after the next list of the tape recycled the entries; `steps` are its entries, every parent is one of them, a file's write shows its checksum done | `GET .../job` answers after the registry forgot |
