# UT_Gantt

`tests/UT_Gantt.py` tests [journal_to_gantt.py](../journal_to_gantt.md).

| Test | Scenario | Why |
|------|----------|-----|
| `A_chart` | time starts at 0, no file name reaches the chart, a failed step is marked | charts are published |
| `B_journalctl` | the output of `journalctl -o short-iso-precise` is read too, only lines of the domain `JOB` | |
