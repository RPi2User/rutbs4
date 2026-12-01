# Log

`backend/Log.py`: the log of every program of tbkd. `Log` (static), `LogEntry`, `JobRef`.

## Purpose

One log for the backend, the command line programs and the log service: readable in a terminal, correctly
prioritised in the journal, and readable by a client through `GET /host/log` without parsing text.

## Design

- **An entry is fields, not text.** A `LogEntry` holds `action`, `affects` and, where they say something, `event`,
  `state`, `elapsed_ms`, `change`, `job` (a `JobRef`: entry id, drive, kind), `status`, `exit_code`, `details`,
  `stderr`, `traceback`. The line is made from the fields; a client reads the fields.
- **Domains** with their own level: `REST`, `TAPE`, `JOB`, `TOC` (and `SCHED`, unused). `TBKD_LOG=TAPE=DEBUG,REST=WARNING`
  sets levels, every other domain stays at INFO.
- **Two line formats, one stream (stderr).** Under systemd (`JOURNAL_STREAM` is set) a line is
  `<priority>DOMAIN text`: journald adds the time and `journalctl -p err` works. In a terminal the line starts
  with time and level. Colours only in a terminal and without `NO_COLOR`.
- **The newest 10 000 entries stay in memory** (`Log.KEPT`) as dicts with `number`, `time`, `domain`, `level`.
  Numbers start at the current time in ms and count up, so they keep growing across restarts and a client can poll
  with `after=<last number>`. Nothing is redacted: file names and paths are part of the log.
- **Optional remote copy.** With `TBKD_LOGD=<url>` every entry is also posted to the log service
  ([logd.py](../logd.md)) by a background thread; a slow or missing service costs nothing, unsent entries are dropped.
- A plain text record (from a library or Flask) becomes the action `MESSAGE`.

## How it works

```python
Log.setup()                                             # once, from main()
Log.get("TAPE").info(LogEntry("RESERVE", "/dev/nst0", state="COMPLETED"))
```

The text has two columns: what happened (28 characters) and what it concerns; exit code, details and STDERR follow
indented below. Job steps put event, kind, state and duration in the first column:

```
<3>JOB   END   TAPE FAILED       0.1s WRITE d03/f00003.bin
<3>JOB                                exit code 1
```

| Member | |
|--------|---|
| `Log.setup(spec, stream, journal, remote, color)` | handlers and levels; defaults from the environment. A second call replaces the first |
| `Log.get(domain)` | the logger of a domain, `ValueError` for an unknown one |
| `Log.parse(spec)` | `"TAPE=DEBUG"` → `{"TAPE": 10}`, `ValueError` for unknown domains or levels |
| `Log.entries(after)` | the kept entries with a higher number, oldest first |
| `LogEntry._asdict()`, `LogEntry.of(dict)` | the entry as JSON and back (used by `logd.py`) |

## TODO

- The log service is to move into tbkd (one service only). It is open whether entries from outside need a path at all;
  without one, `logd.py`, its unit and `TBKD_LOGD` go away.
- `SCHED` is never used.

## Tests

[UT_Log](../tests/UT_Log.md); the journal of `Job` in [UT_Job](../tests/UT_Job.md) (`AZ`, `BA`).
