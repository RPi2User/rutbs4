# Main TODO Scratchpad

## Before main (as of 2026-11-30)

`logging` is a fast forward of `main` (no conflict possible). Since `origin/main`: encryption and checksum in the pipe, no
spool; `Log`; `tbkd` with `/host`; the reservation works for the first time (before, a drive with a tape was never reserved).

State: all unit tests pass without hardware. LTO-3: round trip of 10 files (9.4 GiB) with the pipes byte identical (written with
`0c30805`, restored with `de1b2e6`), but without a reservation. LTO-8: nothing since the review of 2026-11-22 (and the sense
codes of 2026-11-28). Old and new `openssl` calls read each other in all four modes, the TOC format did not change.

- The `Medium Error, Cartridge fault` of the LTO-3 on mule (2026-11-29 and -30) came from the power supply of the workstation.
  Since the drive and its fan have lines of their own (2026-11-30, 15:21) there was none. If it comes back: new power supply.
- LTO-3, needed before the merge:
  - [x] The tests of the real drive (`TBKD_TEST_TAPE=1`): `UT_ReadJob` E and F, `UT_Tape` JA (2026-11-30).
  - [x] A big round trip with the drive reserved: 18 files, 50 GiB, `0f5d899`, byte identical, no error of the drive
        (written in 20 min, the tape waited 3 min for checksums at the start and 3 min between files; restored in 16 min).
  - [x] Reservation (2026-11-30, `5568188`): taken at the start, kept across eject and load, released by a stop, still held
        after a crash and released by restart and stop.
  - [ ] What is left of a reservation after a power cycle of the drive; a stop while a rewind or eject runs (unit tested only).
  - [ ] Stop in the middle of a write and of a restore (SIGTERM): no `dd` or `openssl` stays behind, the job is not good.
  - [x] A write protected tape (2026-11-30): write, format and benchmark are refused, a `dd` fails (`Read-only file
        system`), the first TOC can be read, nothing changed on the tape.
  - [x] Reboot with the current `tbkd`: the drive is found and reserved (2026-11-30 15:21).
- LTO-8, only when the tape of the backup is out. **Until then neither `tbkd` nor a script of this branch is started
  there:** `TD_Pool` now really reserves the drive (what that does to the second path is not known) and the heartbeat asks it
  every 30 s.
  - [ ] Round trip, compared byte by byte; a restore of a tape written by `origin/main`.
  - [ ] Rate of the pipes: does `dd | openssl -d | tee | openssl sha256` keep up with the drive?
  - [ ] The reservation and the second path; the cartridge memory.

Found on the way, open:
- After a hardware fault the drive is `NOT_READY` and a job is refused with "The drive is loading or unloading a tape".
- A drive that is known keeps its object: after a power cycle it is reserved again only after a restart of tbkd.

## Other

- Names: "the backend" is "tbkd" (done, Version 4.0.0), "the CLI" is "tbk" as successor to tbk-v3 with its init. Version 4.0.0,
  "the GUI" will be "Manager for tbk / tbk-manager" with init. Version 4.0.0
- Drive state machine: ask the drive for its state before every action except trivial ones (CM read, status). Find the SCSI query that shows "busy" while a write runs. See DESIGN.md, "Drives".
- **At the drive, as soon as somebody can load a tape** (as of 2026-11-22):
  - LTO-8: is the fingerprint still in the chip after an eject and a new load?
  - LTO-3: a job is refused with `NOT_READY` while the tape loads (only unit tested).
- **At the drive, nobody has to be there:**
  - LTO-8: does the reservation (`TapeDrive.reserve()`) of one path stop the other path (`/dev/nst1`)? Not before the backup is done.
  - LTO-8: does `nstX` of the second path say `EBUSY` while a write runs on the first one? (see the drive state machine)
  - LTO-8: a rewind from the end of a full tape.
- **Plan for the small things (2026-11-29), in this order:**
  1. *Ctrl+C leaves the spool behind:* gone with the spool, there is none any more (2026-11-29).
  2. *`UT_TableOfContent.G`:* does not fail any more (0 of 300 runs on 2026-11-29: 200 under full load here, 100 on mule next to the ceph cluster); entry and note in SOURCES.md removed.
  3. *Fixtures `cksum/test100.raw` and `encryption/test100.raw`.* Obsolete: `UT_Checksum` and `UT_Encryption` make their files with
     `fixtures.raw()` (seeded, 16 MiB), nothing is searched on a disk. Remove the entry.
  4. *`UnitTest.sh` should end with an error if a test failed.* Obsolete: it is `exec python3 -m unittest ...`, the exit code is that of
     unittest (checked: 1 after a failing test). Remove the entry.
  5. *Fingerprint:* decided and built 2026-11-29: the known one is always used, only an explicit format makes or changes it (DESIGN.md, `Fingerprint`, `format_tape.py`).
     Still open: the block size benchmark overwrites the begin of the tape, so a tape without a chip needs a format afterwards.
- **Benchmark:** the ideal rate of LTO-8 is that of a full height drive (360 MB/s), a half height one has 300; the warning always comes there.
- **Restore: checksum in the stream** (decided and built 2026-11-29): the checksum of the decrypted bytes is made while the tape is read
  (`dd | openssl -d | tee file | openssl sha256 -r`), the compare is a step after the last TOC, no second read. Measured on mule: 15 min 41 s for 50 GiB
  (2 threads, one HDD), 18 of 18 files identical; the first version read every file twice and took 47 min. It does not check what the disk made of the bytes.
- **Thread limit on a single disk:** the default of 4 is meant for a RAID of four disks. On a single HDD (mule) it is `--threads 1`, the operator sets it.
- **REST backend:** `tbkd.py`; the greeting and the paths below `/host` are ported (2026-11-30). Still in the old `rest/` (not
  runnable): the paths below `/drive` including the TOC ones. The way the drive is driven (Job, TapeDrive, WriteJob,
  ReadJob) ran on real LTO-3 and LTO-8 hardware, for the current state see "Before main". To do with the next paths:
  - **Log:** `drive_eject` answers 202 at once, the result is in the domain `TAPE` (`TapeDrive` writes it).
  - **Status** (DESIGN.md): the command line argument for the machine id file is not there (`--toc-dir` is); the interval of
    the heartbeat cannot be set through the API. Nothing writes through the API yet, so the TOC library stays empty.
  - **Jobs through REST:** `JobBusy` is the 409; the job object (`WriteJob`, `ReadJob`) of a caller goes when its list goes.
  - **Tape changed unnoticed:** a tape swapped between two heartbeats that looks the same keeps the old chip data in the status
    until a job asks.
  - **Scripts next to tbkd:** the heartbeat asks the drives every 30 s; if a script on the same host runs a job, a `dd` that
    opens the drive in that moment gets `EBUSY`. Goes away with the scripts.
  - **Logger into tbkd** (DESIGN.md, one service only): open whether a path to write entries is needed at all, there is no
    command line, every client uses REST. Without it `logd.py`, its unit and `TBKD_LOGD` can go. With it: tbkd listens on all
    addresses without a login, the request log must not write an entry of its own for every entry, no `TBKD_LOGD` for tbkd.
  - **TOC through the API** (2026-11-30): an interface where a TOC is decrypted and, if wanted, imported into the library.
    The clear text TOCs (`*.plain.json` of a restore) are there to evaluate the TOC, which is often called too verbose, see the
    slim proposal [examples/toc_proposal_plain.json](examples/toc_proposal_plain.json). Proposal: with the interface a restore
    need not write them any more.
  - `release`: `POST /host/drive/<id>/release` gives one drive back to the admin while tbkd runs (`TapeDrive.release()`, the
    heartbeat leaves a released drive alone). A stop of tbkd releases all of them already.
  - **Cancel and abort** (DESIGN.md, 2026-11-30) as requests of the API. The write of a `FAILED` TOC of a cancel is the same
    step as for a tape without space left, see below. To settle when it is built: after a canceled restore the kept files
    cannot be checked, their checksums are in the trailing TOC that was not read.
  - `format`: make or change the fingerprint (`Fingerprint.format()`, what `format_tape.py` does), destructive, needs an explicit confirmation.
- **RC:** Tape format with the bandwidth measurement / block size benchmark (destructive on purpose), result into the cartridge memory. See [TapeFormat.md](TapeFormat.md).
- **Invalidate the tape if there is no space left.** If the write fails with "No space left on device", the tape gets a
  new TOC at its begin: state `FAILED` and an **empty body**, the files are removed from it. Nobody must get the idea that
  files 1..n-1 were written successfully. Then rewind, eject and raise the error; the operator starts over from the begin.
  - Writing at the begin also ends the data there (measured on the LTO-3, 2026-11-22: a read behind the new file 0 ends at
    the end of the data). The old files cannot be restored any more. It is not a secure erase.
  - `TOC_State.FAILED` exists already and the TOC format stays as it is.
  - Decided 2026-11-22: **the trailing TOC decides whether the files were restored.** The leading TOC only says whether
    something happened to the tape and what the chances are. It is not enough to call a restore good.
  - Best effort: if the drive does not take the write (or the host is gone), the leading TOC still says `IDLE` and only
    the missing trailing TOC shows it. That marker has to stay.
  - The reason is in what `dd` says ("No space left on device"), `dd` runs with `LC_ALL=C` for that.
  - Decided 2026-11-22: the same steps run if a file (not only the trailing TOC) hits the end of the tape.
  - Decided 2026-11-22, done: **without the trailing TOC the tape is not valid**, `ReadJob` has no fallback to a copy. The operator does not know a TOC at all, only that the files are kept safely.
- Nice to have, later: `dd` at the end of a real tape (is it "No space left on device"?). Until then it is only known from a loop device.
- **Job lists: look closely at the tasks the Job system works on.** The host calls `Read()` or `Write()`; the request is
  turned into a list of steps whose order is strictly defined by the context. The program, not the caller, is smart enough
  to start the right processes.

  ```
  Read():   Rewind(), ReadFile() -> TOC, for file in TOC.Files(): ReadFile(), ReadFile() -> TOC, Rewind(), Eject()
  Write():  Rewind(), ReadCM(), CreateTOC(), Write(TOC), Write(Folder[]), Write(TOC), Rewind(), Eject()
  if the trailing Write(TOC) fails and there is no space left:
            ClearTOCBody(), Rewind(), Eject(), RAISE ERROR
  ```

  - The TOC is a regular JSON file that is always written at the begin and at the end (hardcoded), by the same `Write()` /
    `Read()` as any other file.
  - For the failure list to reach the tape it needs a write in between. Proposal: `ClearTOCBody(), Rewind(), Write(TOC),
    Rewind(), Eject(), RAISE ERROR`.
  - `ReadCM()` is optional, as everything beyond the five basics (list of `nstX`, rewind, eject, dd in, dd out). Without
    a chip the list is the same.
  - A step on a file is chosen by the context:

    | Context | Write | Read |
    |---------|-------|------|
    | plain, no checksum | `WriteFile()` | `ReadFile()` |
    | plain, checksum | `CreateChecksum()` + `WriteFile()` | `ReadFileValidate()` |
    | encrypted, no checksum | `WriteEncryptFile()` | `ReadDecrypt()` |
    | encrypted, checksum | `CreateChecksum()` + `WriteEncryptFile()` | `ReadDecryptValidate()` |

  - With the TOC as it is, the checksums must be known before the leading TOC is written, so `CreateChecksum()` of all
    files comes before `CreateTOC()`.
  - The combined steps are pipes (`openssl | dd`). The exit code of a pipe is that of its last program, so a failing
    `openssl` could pass unnoticed and leave a truncated file on the tape. They need `pipefail` (bash, not `sh`) or two
    processes that are both checked.
  - Decided 2026-11-22: `Eject()` stays on request only.
- **Research: everything in one go.** Make the checksum while reading, encrypt, and feed the tape so fast that it never
  stops. Measured on the LTO-8 (214 GB, 2026-11-20): the write job took 44 min and the restore 53 min, the tape alone needs
  about 16 min, because checksum, encryption and tape run one after the other.
  - **Done 2026-11-29:** the checksums are in the trailing TOC, the tape starts with the first file, the largest file first (see DESIGN.md).
    Still to measure on the LTO-8 (after its backup): how much of the 43 minutes of idle time is gone with 227 files and 4 threads.
  - Every byte is read **at least twice**: (1) always, to make the checksum; (2) to write it, or to encrypt and write it.
    Reading twice is wanted: if the link to the SAN fails under the stress of the first read, a single pass would put
    corrupt data on the tape.
  - Decided 2026-11-29: no encrypted copy. `openssl ... < file | dd of=/dev/nstX`, the storage need is that of the data (the S3 case with a local copy comes with `File.Get`).
  - Checksum and encryption must each be skippable. Both on is the sensible default: in the enterprise world everything
    is taken out of the storage medium.
  - Resources are limited: source and tape share disks and link. The tape should be served first, and the operator sets the thread limit (`--threads`) for his source.
  - **Test plan (read only):** a large live VM disk on the big share (about 1 TiB). The checksum of a disk that a VM is
    writing to changes while it is read, so only `write()` and `encrypt() + write()` can be measured, not the integrity.
    Measure how long the tape is busy over the whole job.


