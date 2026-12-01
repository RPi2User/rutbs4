# logd

`logd.py` and `tbkd-logd.service`: a small service that receives log entries over HTTP.

## Purpose

Programs that run next to tbkd (the command line programs, a script on the host) can send their entries to one
place, where they are written with `Log`, so under systemd they land in one journal in the order they arrive.
`Log` posts there when `TBKD_LOGD` is set.

## Design

- Standard library only (`http.server`), so it runs without Flask.
- `POST /log` with the fields of a `LogEntry` (`LogEntry.of()`): `domain` and `action` are required, `level`
  defaults to INFO. Answer 204, or 400 with the reason; 404 for another path, 413 above 64 KiB.
- A field cannot fake a line of its own: the line is built from typed fields, and every line of a multi-line field
  gets the prefix (and journal priority) of the entry.
- An entry below the level of its domain (`TBKD_LOG`) is accepted and dropped.
- Listens on `127.0.0.1:5534` without login; `--host 0.0.0.0` opens it to the network. The service itself must not
  have `TBKD_LOGD` set.

```
python3 logd.py [--host 127.0.0.1] [--port 5534]
curl -X POST http://127.0.0.1:5534/log -d '{"domain": "TAPE", "action": "HELLO"}'
```

The unit starts it from `/opt/rutbs4` with `Restart=on-failure`.

## TODO

It is decided that the receiver moves into tbkd and this service goes away. Open: whether a path for outside entries
is needed at all, since every client talks REST.

## Tests

[UT_Logd](tests/UT_Logd.md).
