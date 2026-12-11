# UT_BlockSizeBenchmark

`tests/UT_BlockSizeBenchmark.py` tests [BlockSizeBenchmark](../backend/BlockSizeBenchmark.md): the rule as a pure
function, and the run list on a fake drive. Needs `openssl`, `dd`.

| Test | Scenario | Why |
|------|----------|-----|
| `A_candidates` | 128K first; labels such as `256K`, `1M` | |
| `B_rule` | at least 90 % of the ideal rate is enough, the smallest of those wins | |
| `C_warningAndDefault` | below 90 %: a warning with the usable percentage, the best is the yardstick; nothing measured: 128K | a half height drive is not an error |
| `D_unknownIdeal` | no ideal rate: the best measured rate is the yardstick | |
| `E_wholeRunList` | rewind, test data, ..., rewind; every candidate measured; each result names its write in `steps`, the write its rewind | `job` shows what a waiting candidate waits for |
| `F_everyWriteFails` | every write fails: the other steps and the final rewind still run; `FAILED`, 128K and the note; `messages` has what the first write said | a refused block size stops nothing |
| `G_refused` | no tape, write protected: refused up front | |
| `H_middleOfTheRun` | the rate is that of the middle; spin up and spin down do not count | short runs misled before |
| `I_fallback` | 64K is measured but only picked if nothing bigger works | |
| `J_keptAfterTheRegistryForgot` | a list of the drive; results and state stay after the next list of the drive recycled the entries | the benchmark is read when it is done, not while |
| `K_cancelAndAbort` | a request ends the benchmark in its second candidate: the first stays measured, the others not; a cancel still rewinds, an abort does not; `messages` says so | what was measured is worth keeping |
