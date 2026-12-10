# UT_Fingerprint

`tests/UT_Fingerprint.py` tests [Fingerprint](../backend/Fingerprint.md) with a fake drive and a fake chip. Needs `openssl`.
`format()` is a [FormatJob](../backend/FormatJob.md), waited for: these tests run unchanged through it; the job
itself is tested in [UT_FormatJob](UT_FormatJob.md).

| Test | Scenario | Why |
|------|----------|-----|
| `A_theTocDecides` | whatever the chip says, a tape with a leading TOC is used; `of()` is the chip's fingerprint, else the TOC's | the chip is optional |
| `B_formatWritesABlankToc` | without a chip a format writes a `BLANK` TOC with a random fingerprint; a second format makes another | |
| `C_noCleanTocIsRefused` | a blank tape, foreign data, a TOC without fingerprint: refused with the reason; `JobBusy` passes through | the operator must see why |
| `D_emptyChipGetsOne` | an empty chip gets the new fingerprint; the next format keeps it | |
| `E_refusals` | nothing is written to an unformatted tape; a formatted (`BLANK`) one cannot be restored | |
| `F_writeUsesTheFormattedOne` | format, then write: both TOCs of the write carry the formatted fingerprint | a write never makes one |
| `G_emptyChipThatTakesNothing` | an empty chip that refuses the write stops nothing | |
| `H_aChipWithSomethingIsNeverWritten` | a chip that holds anything is never overwritten | |
| `I_writtenWithoutTheChipThenWithIt` | one cartridge, formatted on a drive that cannot reach the chip, restored on one that can: the restore says so, the next write takes the chip's | two drives, one tape |
