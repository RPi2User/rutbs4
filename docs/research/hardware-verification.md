# Verified on hardware

What was run on the real drives, beyond the unit tests.

## LTO-3 (IBM ULTRIUM-TD3, `aic79xx`)

- All unit tests, including `UT_ReadJob` E and F and `UT_Tape` JA.
- A round trip of 18 files, 50 GiB, with the drive reserved: byte identical
  ([concurrency-lto3.md](concurrency-lto3.md)).
- A write protected tape: write, format and benchmark are refused, a `dd` fails, reading works, nothing changes.
- The reservation: taken at the start, kept across eject and load, released by a stop, held after a crash and released
  by restart and stop; after a reboot the drive is found and reserved.
- A stop of tbkd in the middle of a write, a restore and an eject: nothing stays behind and the drive is released
  (after a write at the second try, while it was busy). A stopped write leaves no trailing TOC. Stopping a restore can
  take 16 s, while `tee` still writes to the disk.
- Files written with the old and the new `openssl` pipes read each other in all four modes.
- The block size benchmark ([block-size-benchmark.md](block-size-benchmark.md)).
- Eject and load.

## LTO-8 (IBM ULT3580-HH8, SAS, two paths)

- Round trips, encrypted and plain, byte identical; the first restore of 1.4 GB in 15 files.
- Rewind, status, density, serial and `EBUSY` through the ioctls.
- Reading and writing the cartridge memory, on both paths.
- The reservation against the second path.
- The answers of a blank tape ([blank-tape.md](blank-tape.md)).

## Not yet verified

- The cartridge memory after an eject and a new load (LTO-8).
- A round trip with the current pipes on the LTO-8, and whether the restore pipe keeps up with its rate.
- A rewind from the end of a full LTO-8 tape; what `dd` says at the physical end of a tape.
- What is left of a reservation after a power cycle of the drive.
- Whether the second path of the LTO-8 reports EBUSY while a write runs on the first.
