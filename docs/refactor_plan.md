# Refactoring round rutbs → tbkd (branch `refactor/tbkd`)

Decided 2026-11-26/28. One commit per step, the tests run after every step.

## Ground rules

- **Every** object and every class has `_asdict()` and `__str__()`; static classes get a `@staticmethod _asdict()`.
  `__str__()` is always `return json.dumps(self._asdict(), indent=2)`. JSON is the primary interface.
- JSON keys: **snake_case** everywhere.
- `_asdict()` stays verbose and stays the format of the TOC on tape (debug and support need the context).
  Secrets (key, IV) are not redacted.
- The TOC gets smaller through a better object structure (e.g. inheritance), not by dropping fields ad hoc.

## Decisions

- Rename: **hard cut**, tapes written as `rutbs` are not read any more. Version stays 4.0.0.
  `Version.NAME = "tbkd"` is the TOC header `format` and the app name in the cartridge memory (the CM is optional).
  Only strings are renamed (no new package or script layout). Prefix `TBKD_` (`TBKD_KEY`, `TBKD_BENCH_KEY`,
  `TBKD_PASSPHRASE`, `TBKD_TEST_*`), paths `/opt/tbkd`, `<mount>/tbkd-spool`.
- `Host.py`, `Response.py`, `rbs_backend.py` are archived unchanged in `rest/`; they will be used again.
- New class `TapeType` with `E_TapeType` (`UNKNOWN` default, `CUSTOM` for the override, `LTO_1` … `LTO_10`, `LTO_7_M8`),
  prepared data per type (capacity, rate, density). `TapeType.detect(density)` from MTIOCGET. Replaces the
  `hardware_id` string, the four LTO enums and `TapeDrive.DENSITY`. `Tape` keeps only its runtime state.
- `generic_path` (`/dev/sgX`) stays as information in `TapeDrive` only (every ioctl incl. SG_IO goes through `/dev/nstX`).
- `Key`: `secrets.token_hex()` instead of `openssl rand`, `Key.cmd` goes.
- `Command` stays as it is.
- `TapeDrive`: only `tapeOverride()` stays; `drive_override`, `rewindCommand`, `ejectCommand` move into the tests (`FakeTapeDrive`).
- `File.append()` goes (a restore fills the file with `dd` / `openssl`).
- Tests move to `tests/`, `python3 -m unittest discover`, fixtures made at run time, hardware tests behind an env flag,
  the runner fails with exit code != 0.
- Not in this round: new or started features (points 3 and 5), hardening (point 6).

## Steps

| # | Step | State |
|---|------|-------|
| 0 | Import crash: duplicate `LTO_7` in `E_LTO_Density` → `LTO_7_M8` | done (`775ebd9`) |
| 1 | Tests → `tests/`, runtime fixtures, exit code | done (`c545f21`, `729d219`) |
| 2 | Archive REST into `rest/` (with `UT_Host.py`) | done |
| 3 | Rename rutbs → tbkd (`Version.NAME`, TOC format, CM, env vars, paths, docs, tests) | open |
| 4 | `TapeType` | open |
| 5 | Overrides into the tests, `tapeOverride()` stays | open |
| 6 | `Key` via `secrets` | open |
| 7 | `_asdict()`/`__str__()` rule: `Spool` crash, no envelopes (`{"FILE": …}`, `{"Entry": …}`), static `_asdict()` for `Job`, `Version`, `JobScheduler`, snake_case | open |
| 8 | Small things: tuple values of `ChecksumState`/`E_State`, `Checksum.setType` bug, dead code in `Tape`, `File.append()`, `classDiagram.md` | open |

## Baseline after step 0 (host without a drive)

9 of 16 test files pass. Failing, none of it caused by step 0:

- Checksum, Encryption, File, Command (raw): fixtures under `/mnt/daten/testfiles/rutbs4` missing → step 1
- Spool: `/mnt/daten` is no mount point there → step 1
- TableOfContent G: intermittent, known (`/proc/<pid>/io`)
- Tape HA: the code writes `tbkd` to the CM, the test expects `rutbs` → step 3

## Design round, later

- `TapeIoctl` → static class `TD_Ioctl`. Tape steps block as long as they need; the Job entry runs a "Command" that goes
  to the ioctl instead of a shell. Open: kill and timeout (a hung ioctl in a thread cannot be killed, a subprocess can
  at least be given up), common base class for shell and ioctl steps.
- Context through inheritance instead of copies (Folder → File → Checksum / Encryption).
