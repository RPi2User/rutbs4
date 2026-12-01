# TD_Ioctl

`backend/TD_Ioctl.py`: everything asked of a tape drive except `dd`, as ioctls on `/dev/nstX`. `TD_Ioctl` (static),
`TD_Error`, `SCSI_Refused`, `SG_Header`.

## Purpose

tbkd needs rewind, eject, load, the state of the tape, the serial number, the cartridge memory and the reservation of
a drive. All of it goes through the non-rewinding device of the kernel's `st` driver, from Python, without external
tools.

## Design

- **The operating system only has to give** the list of `nst` devices, rewind, eject, `dd if=` and `dd of=`.
  Everything else is optional and must never stop a job.
- **No `mt`, no sg3_utils, no `/dev/sgX`.** Tape operations are `MTIOCTOP` / `MTIOCGET`; SCSI commands are `SG_IO` on
  the same `nst` device. The number of an `sg` device changes with every new disk; the `nst` device is the one the
  jobs use anyway.
- **Rewind and eject go through the driver, not around it.** A read at the end of the data latches the `st` driver
  (every later read fails with EIO); only a positioning through the driver clears that, a rewind sent with `sg_raw`
  does not. The two paths of a dual-ported drive also keep their own position until the driver rewinds.
- **The device is opened with `O_NONBLOCK`.** A normal open waits two minutes for a tape. So a rewind answers at
  once and is the question whether the drive can take an order.
- **The driver waits for the drive.** `MTREW`, `MTOFFL` and `MTLOAD` return when the drive has finished, because `st`
  sends them without the IMMED bit unless the option `MT_ST_NOWAIT` is set (it is off by default,
  `drivers/scsi/st.c`). The same is why `mt` blocks.
- **A rewind also sets variable block mode** (`MTSETBLK 0`). A fixed mode (`mt setblk`, `stinit`, another program)
  survives a rewind; `dd` block sizes then have no effect and a file that is no multiple of the block fails in the
  middle. A drive that refuses the switch fails the rewind, before anything is written.
- **Every refusal is a `TD_Error`** whose `exitCode` is the answer of a step to `TapeDrive`. What a drive says is a
  hint; where it says nothing useful, an EIO on a rewind with a drive that is neither online nor empty is `NOT_READY`.
- **Every CDB has exactly the length of its opcode.** A padded INQUIRY once hung a parallel SCSI bus until the
  host was rebooted.
- **Reservation** (SCSI PERSISTENT RESERVE, type "exclusive access"): whoever starts tbkd owns the drives. The key is
  the first 8 bytes of `/etc/machine-id` (`tbkd` where there is none), so it names the host; it is no secret. A
  reservation belongs to the path (initiator port), not to the program: a process of the same host on the same path is
  not stopped, the second path of a drive is (measured on the LTO-8).

## How it works

| Function | |
|----------|---|
| `rewind(dev)` | `MTREW`, then `MTSETBLK 0` |
| `eject(dev)` | `MTOFFL` (rewind and unload) |
| `load(dev)` | `MTLOAD`: a cartridge that is in the drive but unloaded |
| `status(dev)` | `MTIOCGET`: `noTape`, `writeProtect`, `beginOfTape`, `online`, `density`, `blocksize` |
| `ready(dev)` | TEST UNIT READY: `{"ready": True}` or sense key, ASC, ASCQ |
| `explain(answer)` | the exit code an answer of `ready()` stands for, 0 if unknown |
| `serial(dev)` | INQUIRY, VPD page 0x80 |
| `readAttributes(dev)`, `writeAttributes(dev, values)` | the cartridge memory |
| `reserve(dev)`, `release(dev)`, `reservation(dev)` | register and reserve; release and unregister; who holds it |

| Exit code | State | Cause |
|-----------|-------|-------|
| 10 `NO_MEDIUM` | `NO_TAPE` | ENOMEDIUM, or sense 3A/00 |
| 11 `BUSY` | `BUSY` | EBUSY: somebody has the device open (a running `dd`) |
| 12 `NOT_READY` | `NOT_READY` | sense 04/xx, or EIO while neither online nor empty |
| 13 `UNLOADED` | `UNLOADED` | sense 04/02: cartridge in, not loaded |
| 14 `RESERVED` | `RESERVED` | SCSI status 0x18, reservation conflict |
| 1 | `ERROR` | anything else |

SCSI commands time out after 20 s, the questions (TEST UNIT READY, INQUIRY, PERSISTENT RESERVE IN) after 2 s.

## Research results

Measured on an LTO-3 (IBM ULTRIUM-TD3) and an LTO-8 (IBM ULT3580-HH8):

- TEST UNIT READY after an eject: `04/02` while the cartridge is still in the drive, `3A/00` once it is taken out,
  `04/01` while a new one loads (9 s on the LTO-3, 15 s on the LTO-8). `MTLOAD` brings an unloaded cartridge back in
  14 s on both. After a load the driver does not report begin of tape.
- Without a sense (older code path): neither online nor empty for 10 s while loading and 6 s after an eject (LTO-3).
- EBUSY after an aborted write lasts until the drive has emptied its buffer: about 15 s on the LTO-8, 8 s on the LTO-3.
- The reservation works on the LTO-3; a wrong key cannot release it.

## Tests

[UT_TapeDrive](../tests/UT_TapeDrive.md) (`H`, `K`, `GC`, `GF`).
