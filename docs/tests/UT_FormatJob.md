# UT_FormatJob

`tests/UT_FormatJob.py` tests [FormatJob](../backend/FormatJob.md) with a fake tape (a directory of tape files) and a
fake chip. Needs `openssl`, `dd`.

| Test | Scenario | Why |
|------|----------|-----|
| `A_queuedNotWaited` | `queue()` returns four entries at once, nothing has run: `RUNNING`, no fingerprint, no header yet; a list of the drive; only once. Then `COMPLETED`: the `BLANK` TOC is the only tape file, plain, with the fingerprint; `_asdict()` in full, `steps` with the write of the TOC after the first rewind; the same after the next list of the drive recycled the entries | tbkd answers at once and shows the job later |
| `B_library` | the `BLANK` TOC is kept in the library under its fingerprint | |
| `C_theChip` | an empty chip gets the fingerprint of the TOC, the job waits for it, its write is the fifth step, the next format keeps it and writes the chip no more; a chip with a fingerprint gives it to the TOC; a chip that holds what is no fingerprint keeps it, the TOC gets a new one and a message says so; neither is written | the chip wins, and is never overwritten |
| `D_aChipThatTakesNothing` | an empty chip refuses the fingerprint, or does not keep it: `COMPLETED`, the TOC has it, one message says so | the chip is optional |
| `E_notWritten` | the TOC cannot be written: `FAILED` with what `dd` said; the chip is not written and nothing goes into the library | the chip follows only a TOC on the tape |
| `F_refusals` | no tape, a write protected one: `ValueError`; a job of the drive that runs: `JobBusy`; nothing written | |
| `G_sideBySide` | two drives format at once while a job of the host runs, each with its own fingerprint | a list of the drive, not of the host |
| `H_cancelAndAbort` | a request ends the format in its first rewind: a cancel still runs the closing rewind and check, an abort neither; no TOC is written, the chip gets nothing, the message says the tape needs a format | a format ended half way leaves no TOC |
