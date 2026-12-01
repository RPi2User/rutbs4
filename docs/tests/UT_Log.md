# UT_Log

`tests/UT_Log.py` tests [Log](../backend/Log.md).

| Test | Scenario | Why |
|------|----------|-----|
| `AA_parse` | domains and levels of `TBKD_LOG`; anything unknown is refused | a typo must not silently log nothing |
| `AB_journal` | under systemd: priority and domain, no time; several lines are several entries | `journalctl -p err` must work |
| `AC_terminal` | in a terminal: time, level, domain | |
| `AD_levels_per_domain` | one domain on DEBUG, one silenced, the rest INFO | |
| `AE_setup_twice` | a second `setup()` does not write every line twice | tests and programs call it again |
| `AF_remote` | every entry also goes to the log service; the program ends after the last one is sent; no service is no problem | a missing service must cost nothing |
| `AG_color` | colours in a terminal only, never in a file or the journal | |
| `AH_entries` | the newest entries are kept as numbered dicts; `after` gives only the later ones | `GET /host/log` is polled |
| `AI_entry` | the text is made from the fields; the dict leaves out empty fields and makes the same entry again | clients read fields, `logd` rebuilds entries |
