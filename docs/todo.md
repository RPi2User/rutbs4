# Main TODO Scratchpad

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
- **From the review of 2026-11-22**, read in the code, not reproduced:
  - `ReadJob` checks the free space of spool and target one by one, not together if both are on one mount.
  - `Job.Flush(killRunning=False)` removes a finished parent of an entry that still waits for others (`waitFor`): `LookupError` at the next tick?
  - `ReadJob.queue()` makes the empty target files before the spool: if it is refused then, they stay and the next try says "exists already"
    (since `0d18afe`, before that the spool was left behind instead).
  - `Job.KillAtExit()` is called by the command line programs; the REST backend needs it as well when it is ported.
- **Plan for the small things (2026-11-29), in this order; nothing of it is built yet:**
  1. *Ctrl+C leaves the spool behind (seen on both hosts).* Cause: Ctrl+C is a `KeyboardInterrupt`, `Job.KillAtExit()` flushes the queue
     (kills what runs) but the closing step that removes the spool is a queued Entry and never runs. Fix: `Spool.create()` registers
     `atexit.register(self.remove)` (`remove()` can be called twice, it ignores what is gone; it refuses a path that is no spool). About
     10 lines. Test: a child process starts a `WriteJob` on a fake drive, the test sends it SIGINT and SIGTERM, then the spool directory is gone.
  2. *`UT_TableOfContent.G` "fails in one of four runs".* Not reproducible any more: 0 failures in 40 single runs and 15 runs of the file
     (2026-11-29). Plan: 200 runs under load (`stress` on 8 CPUs) on this host and on mule. No failure: remove this entry and the note in
     SOURCES.md. A failure: keep its output (which text was compared), fix the test so that it does not depend on the `/proc/<pid>/io` message.
  3. *Fixtures `cksum/test100.raw` and `encryption/test100.raw`.* Obsolete: `UT_Checksum` and `UT_Encryption` make their files with
     `fixtures.raw()` (seeded, 16 MiB), nothing is searched on a disk. Remove the entry.
  4. *`UnitTest.sh` should end with an error if a test failed.* Obsolete: it is `exec python3 -m unittest ...`, the exit code is that of
     unittest (checked: 1 after a failing test). Remove the entry.
  5. *DESIGN.md says the TOC takes the fingerprint of the chip if there is one.* True since `0a587c8` (`WriteJob(fingerprint=)`, the scripts
     read it from the cartridge memory). Only the second half is open: a tape whose chip is refused (LTO-3 on the `aic79xx` HBA) gets a
     new fingerprint every time it is written, so it is not the same tape for the TOC copies. Decide: accept (as now), or keep the
     fingerprint of the first TOC on the tape and read it back when the tape is written again.
- **Benchmark:** the ideal rate of LTO-8 is that of a full height drive (360 MB/s), a half height one has 300; the warning always comes there.
- **REST backend:** does not start on a host with a drive (`Host.get_drives()` uses the old `TapeDrive` arguments), `Status` and `TableOfContent` are
  undefined in `rbs_backend.py`. Known, see DESIGN.md, "Milestone and what comes after".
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
  - The spool is not stupid either, also if it is bigger than the tape (`LTO_CAP`): the tape needs the file locally
    anyway, with S3 in mind (`File.Get`). It needs a window (a limit of how many encrypted files may wait for the tape)
    and each `.crypt` is removed as soon as it is on the tape; today the spool holds everything until the end.
  - Checksum and encryption must each be skippable. Both on is the sensible default: in the enterprise world everything
    is taken out of the storage medium.
  - Resources are limited: fast storage for the spool is clear, but source, spool and tape share disks and link.
    The tape should be served first.
  - **Test plan (read only):** a large live VM disk on the big share (about 1 TiB). The checksum of a disk that a VM is
    writing to changes while it is read, so only `write()` and `encrypt() + write()` can be measured, not the integrity.
    Measure how long the tape is busy over the whole job.


