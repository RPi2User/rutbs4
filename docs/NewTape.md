# What a new tape looks like

Measured on 2026-12-01 with a factory new LTO-8 cartridge in an IBM ULT3580-HH8, Linux 7.0, `st` driver. A used LTO-3
cartridge (IBM ULTRIUM-TD3, Linux 6.12) answers the same way after a short erase: `Input/output error`, `BLANK CHECK`, end of
data, and a write is refused. A factory new one was seen on the LTO-8 only.

- `dd` cannot read a tape that has no recorded data: `Input/output error`. That is no defect.
- Any write ends this, it does not have to be `dd`: one filemark is enough.
- It is about a **blank** tape, not a new one: a used tape behaves the same after a short erase.
- **A tape in this state needs the operator** (see below).

## The factory new cartridge

| Asked | Answer |
|-------|--------|
| drive status | online, begin of tape, no error |
| cartridge memory | readable; application name, version and text label (our fingerprint) are empty |
| load count (chip, `0x0003`) | 1 |
| `dd if=/dev/nst0 bs=256K count=1` | exit 1, `dd: error reading '/dev/nst0': Input/output error` |
| SCSI `READ(6)` at block 0 | CHECK CONDITION, `BLANK CHECK`, ASC/ASCQ `00/05` (end of data) |
| SCSI `SPACE` to end of data | good, stays at block 0 |

The sense of the read: `f0 00 08 00 04 00 00 58 00 00 00 00 00 05 30 00 64 02`.

## What changes it

Done in this order on the same cartridge, each read after a rewind:

| State of the tape | `dd` read | `READ(6)` |
|-------------------|-----------|-----------|
| factory new | `Input/output error` | `BLANK CHECK`, `00/05` |
| one filemark (`MTWEOF`, no data) | exit 0, 0 bytes | filemark, `00/01` |
| one 256 KiB block written with `dd` | exit 0, the same bytes (SHA-256) | not asked |
| short erase at the begin of the tape | `Input/output error` | `BLANK CHECK`, `00/05`, the same bytes as when new |

## Why `dd` fails

The drive has nothing to deliver and says `BLANK CHECK`. The `st` driver (`drivers/scsi/st.c`, read in Linux 6.12.113) makes
`EIO` of it, except for the first one right after a filemark, which is a read of 0 bytes (`read_tape()`).

The driver also remembers the end of the data (`st_read()`): after two reads of 0 bytes the next one fails without asking the
drive. Closing the device does not reset that, a positioning through the driver (a rewind) does. A rewind sent past the driver
(`SG_IO`) does not (measured on 2026-11-18).

## The write counter of the chip is no proof

"Total MBytes written in medium life" (`0x0220`) already said 4 on the new cartridge, before anything had been written to its
tape. It said 9 after the filemark, 14 after the block, and stayed at 14 through the erase. Where the first 4 come from is not
known.

## What the operator has to do

A tape is only used if its leading TOC was read cleanly. A blank tape has none: a write job and a restore are refused with the
reason, for example `Cannot read the first TOC: dd: error reading '/dev/nst0': Input/output error. Change the tape, or format it`.
Nothing is written. **tbkd does not format on its own**, the operator decides:

1. Check which tape is in the drive. The same refusal comes for a tape of somebody else and for a tape whose leading TOC cannot
   be read (drive or media error, a rewind that fails). Such a tape may hold data; the reason says what happened.
2. Change the tape, or format it: `python3 format_tape.py`. That writes a TOC with state `BLANK` to the begin of the tape, which
   destroys what was on it, with the fingerprint of the chip; a tape without one gets a new one, in the chip too if that takes it.

The chip is unusable behind a controller whose Linux driver allows 12 byte commands only (seen with `aic79xx`): READ and WRITE
ATTRIBUTE need 16, the kernel refuses them (host status `0x05`). The tape works there as well. A tape formatted there may get
another fingerprint than its chip holds; a drive that reads the chip says so at a restore and takes that of the chip at the next
write.

## Making a tape blank again

**This destroys the data on the tape.** Stop `tbkd`, then a short erase at the begin of the tape:

```
mt -f /dev/nst0 rewind
sg_raw /dev/nst0 19 00 00 00 00 00      # ERASE(6), LONG = 0
mt -f /dev/nst0 rewind
```

The chip is not touched and keeps its fingerprint, but without the TOC the tape counts as unformatted.
