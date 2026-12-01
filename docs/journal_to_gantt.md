# journal_to_gantt

`journal_to_gantt.py`: turns the job journal of a write or restore into a Mermaid Gantt chart.

## Purpose

Whether the drive streams or waits is visible only when the steps are drawn side by side. The chart shows the drive
(`TAPE`) and the checksums and other work (`CPU`) on one time axis.

## How it works

```
python3 write_folder_to_tape.py --dir ... 2> write.log
python3 journal_to_gantt.py write.log --title "50 GiB, 2 threads" > chart.md
```

- Input: the `JOB START` / `JOB END` lines of a terminal log, or `journalctl -u <unit> -o short-iso-precise`.
  Other lines, and system commands (`SYS`), are ignored.
- Time starts at 00:00:00. File names are replaced by numbers in order of appearance, so a chart can be published.
- A restore reads a file and makes its checksum in one pipe: `read+checksum file n`. The compares after the trailing
  TOC (each takes no time, they only wait for the values) are one bar, `compare checksums`.
- A step that did not complete is marked `crit`. Every bar lasts at least one second.

## Tests

[UT_Gantt](tests/UT_Gantt.md).
