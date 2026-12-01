# A blank tape

What a cartridge without recorded data answers, and why `dd` cannot read it.

Measured with a factory new LTO-8 cartridge in an IBM ULT3580-HH8 (Linux 7.0, `st`), and with a used LTO-3 cartridge
in an IBM ULTRIUM-TD3 (Linux 6.12) after a short erase. Both answer the same way.

## The factory new cartridge

| Asked | Answer |
|-------|--------|
| drive status | online, begin of tape, no error |
| cartridge memory | readable; application name, version and text label are empty |
| load count (`0x0003`) | 1 |
| `dd if=/dev/nst0 bs=256K count=1` | exit 1, `dd: error reading '/dev/nst0': Input/output error` |
| SCSI `READ(6)` at block 0 | CHECK CONDITION, BLANK CHECK, ASC/ASCQ `00/05` (end of data) |
| SCSI `SPACE` to end of data | good, stays at block 0 |

Sense of the read: `f0 00 08 00 04 00 00 58 00 00 00 00 00 05 30 00 64 02`.

## What changes it

The same cartridge, each read after a rewind:

| State of the tape | `dd` read | `READ(6)` |
|-------------------|-----------|-----------|
| factory new | Input/output error | BLANK CHECK, `00/05` |
| one filemark (`MTWEOF`, no data) | exit 0, 0 bytes | filemark, `00/01` |
| one 256 KiB block written with `dd` | exit 0, the same bytes (SHA-256) | not asked |
| short erase at the begin of the tape | Input/output error | BLANK CHECK, `00/05`, the same sense as new |

So it is about a **blank** tape, not a new one, and any write ends it.

## Why `dd` fails

The drive has nothing to deliver and says BLANK CHECK. The `st` driver (`drivers/scsi/st.c`, Linux 6.12.113) turns
it into EIO, except for the first one right after a filemark, which becomes a read of 0 bytes (`read_tape()`).

The driver also remembers the end of the data (`st_read()`): after two reads of 0 bytes the next one fails without
asking the drive. Closing the device does not reset that; a positioning through the driver (a rewind) does. A
rewind sent past the driver (`SG_IO`, `sg_raw`) does not.

## The write counter of the chip

"Total MBytes written in medium life" (`0x0220`) said 4 on the new cartridge before anything was written. It said 9
after the filemark, 14 after the block, and stayed 14 through the erase. Where the first 4 come from is unknown. The
counter is no proof that a tape holds data.

## Consequence

A tape without a readable leading TOC is refused with the reason; the operator formats it
([format_tape](../format_tape.md)).
