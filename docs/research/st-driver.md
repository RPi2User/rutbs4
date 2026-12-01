# The st driver and the drives

How the Linux `st` driver and the two test drives behave. Each finding is the reason for a rule in
[TapeDrive](../backend/TapeDrive.md) or [TD_Ioctl](../backend/TD_Ioctl.md).

## Reading

- **End of data latches the driver.** After a read at the end of the recorded data, every later read fails with EIO,
  until the tape is positioned through the driver. A rewind with `sg_raw` (past the driver) does not clear it,
  `mt rewind` does. In `st.c` (`st_read()`) two reads of 0 bytes mark the end, and the next read fails without asking
  the drive. → nothing reads at the end of the data; the TOC says how many files follow.
- **`dd iflag=fullblock` reads across file marks.** After a short last block it reads on into the next tape file: one
  `dd` returned the TOC and all 15 files of a test tape as one piece. → reads never use it.
- **The read buffer must fit the block.** Smaller than the block on tape: ENOMEM. Bigger than the HBA allows: on an
  `aic79xx`, 4M works and 8M fails with EBUSY. → a TOC is always 64K blocks, a file is read with the block size of
  the TOC header.
- **A blank tape answers EIO**, see [blank-tape.md](blank-tape.md).

## Block mode

A fixed block size (set by `mt setblk`, `stinit` or another program) survives a rewind (LTO-3, 512 bytes). The block
size of `dd` then has no effect, and a file that is no multiple of the block fails in the middle with "Invalid
argument". → every rewind sets variable block mode (`MTSETBLK 0`).

## Opening, busy, loading

- A blocking open without a tape waits about 2 minutes (123 s measured); `O_NONBLOCK` answers at once.
- The device can be open once. A second open is EBUSY, also for a status question while a `dd` runs.
- After an aborted write the drive empties its buffer before it takes the next command: about 15 s on the LTO-8,
  8 s on the LTO-3 (EBUSY meanwhile).
- While a tape loads (10 s) and after an eject (6 s) the LTO-3 driver reports neither online nor "no tape", and a
  rewind fails with EIO.
- TEST UNIT READY after an eject: sense `04/02` while the cartridge is in the drive, `3A/00` once it is removed,
  `04/01` while a cartridge loads (9 s LTO-3, 15 s LTO-8). `MTLOAD` loads an ejected cartridge that is still in the
  drive (14 s on both). After a load the driver does not report begin of tape.
- `MTREW` and `MTOFFL` block until the drive is done: `st` sends REZERO UNIT and LOAD/UNLOAD without the IMMED bit
  unless the option `MT_ST_NOWAIT` is set, which is off by default (`ST_NOWAIT 0` in `st_options.h`).
- After a restore the LTO-8 reports its closing rewind done at once; after a write it takes about a minute, and the
  LTO-3 takes the same time after both. Where the LTO-8 spends that time is open. How long a rewind takes depends on
  where on the tape the end of the data lies.
- `sg_raw` waits 20 s by default: the kernel aborted the closing rewind after a 214 GB write on the LTO-8 and the
  job ended `FAILED`. The driver's own ioctl uses its long timeout.

## Two paths

The LTO-8 has two SAS cables: `/dev/nst0` + `/dev/sg12` and `/dev/nst1` + `/dev/sg13` are the same drive with the
same wwid (`naa.50050763121a839e`); the serial is the same too, but the kernel's wwid is what tells it. The driver
keeps the position per path: after an `sg_raw` rewind one path reported begin of tape, the other did not, while the
drive (READ POSITION) was there. After a rewind through the driver both agreed.

## Reservation

- LTO-3: PERSISTENT RESERVE with the machine key works; a wrong key cannot release it. It is kept across eject and
  load, released by a stop of tbkd, still held after a crash (released by a restart and a stop), and taken again
  after a reboot.
- LTO-8: reserved through `nst0`, a question through `nst1` ends with a reservation conflict.
- A reservation belongs to the path (I_T nexus), not to the program: a process of the same host on the same path
  (`mt -f /dev/nst0`) is not stopped.

## SCSI commands and HBAs

- Behind the `aic79xx` (Adaptec 39320A, parallel SCSI) the Linux driver allows CDBs of at most 12 bytes. READ and
  WRITE ATTRIBUTE need 16: refused with host status 0x05. The cartridge memory cannot be used there.
- A CDB whose length did not match its opcode (padded INQUIRY probes) hung the parallel bus: the kernel set the drive
  offline, only a reboot helped. → every CDB has exactly the length of its opcode.
- The density code of MTIOCGET was 0x44 on the LTO-3 and 0x5E on the LTO-8; the medium type of MODE SENSE differs
  between vendors (see [scsi_states.txt](scsi_states.txt)).

## Hardware pitfall

The LTO-3 reported "Medium Error / Cartridge fault" several times and showed error code 2 (power) on its display. The
cause was the power supply of the host: the drive shared a rail with hard disks. With drive and fan on lines of their
own, the fault did not come back.
