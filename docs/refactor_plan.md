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
| 2 | Archive REST into `rest/` (with `UT_Host.py`) | done (`ce0a22d`) |
| 3 | Rename rutbs → tbkd (`Version.NAME`, TOC format, CM, env vars, paths, docs, tests) | done (`3f68551`) |
| 4 | `TapeType` | done (`571e41c`) |
| 5 | Overrides into the tests (`FakeTapeDrive` in `tests/fixtures.py`), `tapeOverride()` stays; the scripts lose `--tape`, `--rewind-cmd`, `--eject-cmd`, `--lto-version` | done (`6257b6b`) |
| 6 | `Key` via `secrets`, `Key.cmd` gone (not in the TOC any more) | done (`558d0f5`) |
| 7 | `_asdict()`/`__str__()` rule: `Spool` crash, no envelopes (`{"FILE": …}`, `{"Entry": …}`), static `_asdict()` for `Job`, `Version`, snake_case (`JobScheduler` is an object: instance methods) | done (`cfd175a`) |
| 8 | Small things: tuple values of `ChecksumState`/`E_State`, `Checksum.setType` bug, dead code in `Tape` (went with step 4), `File.append()`, `classDiagram.md` | done (`d50d2c5`) |

## State (host without a drive)

After step 8: 172 tests pass, 3 skipped (they need the real drive, `TBKD_TEST_TAPE=1`).
`UT_TableOfContent` G is intermittent, known (`/proc/<pid>/io`).

## Design round: ioctl through the Job system (branch `refactor/td-ioctl`)

- `CallCommand`: a function is a `Command` (thread, `result`, exit code). Job, Entry and TapeDrive are unchanged.
- `TD_Ioctl`: static class, `TD_Error(exitCode)`. No command line. `Rewind()`/`Eject()` are `CallCommand`s, `CartridgeMemory` reads and
  writes through `CallCommand` (the tests hand in a fake), `status()`/`serial()` are urgent calls of `Job` (the hand made thread in
  `TapeDrive._ask` is gone).
- Sense (measured 2026-11-28 on the LTO-3 and the LTO-8): `04/02` cartridge in, unloaded (`UNLOADED`, `Load()`); `3A/00` no cartridge; `04/01`
  loading. A help only: a drive that says nothing stays `NOT_READY`, the state is kept in software, only a rewind says begin of tape.
- Progress (done 2026-11-29): `Command.progress()` is 0 to 1 (`-1` if nothing tells), bytes read of `filesize` (`/proc/<pid>/io`, `rchar`) or time of `expected_ms`
  (`TapeDrive.EXPECTED_MS` for rewind, eject, load); a finished Command is 1. `CallCommand` is a `Command`, so there was no second base class to make.
  The throughput (bytes per second) is still to come; a pipe (`openssl | dd`) has no bytes of its own at the pid, it shows `-1`.
- Deadline of queued steps (done 2026-11-29): `Job.Add(deadlineMs=)`, KILLED and the runlist aborted; `TapeDrive.DEADLINE_MS` for rewind, eject, load.
- `TapeDrive` slimmed (387 → 337 lines): `Tape` owns what happens to a tape (`Tape.of()`, `rewound()`, `loaded()`, `moved()`, `refusal()`, `override`), the
  steps take `**queue`, the class attributes that repeated `__init__` are gone.
- Context through inheritance instead of copies (Folder → File → Checksum / Encryption).
