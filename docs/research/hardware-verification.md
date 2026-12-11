# Verified on hardware

What was run on the real drives, beyond the unit tests.

## LTO-3 (IBM ULTRIUM-TD3, `aic79xx`)

- All unit tests, including `UT_ReadJob` E and F and `UT_Tape` JA.
- Round trips of 28 GiB in 5 files with 2 and 4 threads, the drive reserved: byte identical ([concurrency.md](concurrency.md)).
- A write protected tape: write, format and benchmark are refused, a `dd` fails, reading works, nothing changes.
- The reservation: taken at the start, kept across eject and load, released by a stop, held after a crash and released
  by restart and stop; after a reboot the drive is found and reserved.
- A stop of tbkd in the middle of a write, a restore and an eject: nothing stays behind and the drive is released
  (after a write at the second try, while it was busy). A stopped write leaves no trailing TOC. Stopping a restore can
  take 16 s, while `tee` still writes to the disk.
- Files written with the old and the new `openssl` pipes read each other in all four modes.
- The block size benchmark ([block-size-benchmark.md](block-size-benchmark.md)).
- Eject and load.
- Through the API (2026-12-10): the heartbeat's look after a start of tbkd and after a load (`OPEN` with the next
  beat); `toc`; `write` and `restore` of 3.5 GiB in 13 files, encrypted (AES256CBC, SHA256), plain (MD5) and without a
  checksum (`validate: false`, the job says so), byte identical, the heartbeat looks again after each write; while a
  write runs every request of the drive is 409; the 400 and 409 of `write`, `restore` and `benchmark`.
- `format` and `benchmark` through the API (2026-12-10): 128K 69.5 MiB/s, 91 % of the ideal rate; after the
  benchmark the look is `FAILED` (the tape begins with a block larger than 64K, and says so), a format makes it
  `OPEN` again.
- An eject of an `UNLOADED` cartridge: the drive answers EIO; so it is refused (409). After an eject the tape is
  `UNLOADED`, a rewind is refused (409).
- `cancel` and `abort` through the API (2026-12-10 and 2026-12-11): a killed `dd` ends within about 1 s, the rewind
  behind it gets no EBUSY. A cancelled restore keeps the file read to its end, byte identical, and removes the
  others; an aborted one leaves the target as it is; the drive is `IDLE` after both. A cancelled write leaves a
  `CANCELLED` TOC at the begin of the tape: the look is `OPEN` with it, a restore is refused (409). An aborted write
  leaves the leading TOC with its plan: the look says from the TOC library that the write did not end, a restore is
  refused (409) and makes no file. A cancelled benchmark keeps what it measured and says so; a cancelled `toc`
  rewinds.
- A released drive (2026-12-11): every path of the drive is 409 until `reserve`.
- A tape change behind tbkd, as a library makes it (2026-12-11, LOAD UNLOAD with IMMED through SG_IO, the API asked
  every second): tbkd keeps running (same process, no restart), every answer within 0.5 s. The heartbeat follows
  `ONLINE` → `NOT_READY` → `UNLOADED` → `NOT_READY` → `ONLINE`, one `CHANGE` in the log each; `toc` is 409 with the
  reason meanwhile ("not ready", "not loaded"), then 202 and `OPEN`.
- A fingerprint collision (2026-12-11): after the look the leading TOC was replaced behind tbkd (released meanwhile),
  so the drive saw the same tape and `GET` the old look. A `restore` and a `write` then ended `REFUSED` with the
  reason, nothing read or written, the drive `IDLE`, only WARNINGs in the log, the refusal in `/host/errors`; the
  heartbeat looked at the tape again and found the TOC put there.

## LTO-8 (IBM ULT3580-HH8, SAS, two paths)

- Round trips, encrypted and plain, byte identical; 28 GiB in 5 files with 2 and 4 threads
  ([concurrency.md](concurrency.md)).
- Rewind, status, density, serial and `EBUSY` through the ioctls.
- Reading and writing the cartridge memory, on both paths.
- The reservation against the second path.
- The answers of a blank tape ([blank-tape.md](blank-tape.md)).
- `format` through the API (2026-12-10): 202, then `job` `COMPLETED` with the fingerprint and the `BLANK` header
  (drive, LTO_8, 128K, no cipher).
- `benchmark` through the API (2026-12-10): 202 in 4 ms; the journal names each candidate; 128K 276.9 MiB/s, 81 % of
  the full height rate, with the warning of the half height drive
  ([block-size-benchmark.md](block-size-benchmark.md)).

## Not yet verified

- The cartridge memory after an eject and a new load (LTO-8).
- A rewind from the end of a full LTO-8 tape; what `dd` says at the physical end of a tape.
- What is left of a reservation after a power cycle of the drive.
- Whether the second path of the LTO-8 reports EBUSY while a write runs on the first.
