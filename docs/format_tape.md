# format_tape

`format_tape.py`: formats the tape in the first drive ([Fingerprint.format()](backend/Fingerprint.md)).

## Purpose

A tape is only used if its leading TOC can be read. A new or erased tape has none, and the backend never formats on
its own. This program is how the operator does it.

## How it works

```
python3 format_tape.py [--yes]
```

It shows the fingerprint of the tape, or why it cannot be read, then asks (`yes`) unless `--yes` is given. The
format writes a `BLANK` TOC to the begin of the tape, **which destroys everything on it**, with the fingerprint of the
chip or a new one. The tape is rewound, not ejected.

## Operating notes

A job refused with `Cannot read the first TOC: ...` means one of:

| Cause | What to do |
|-------|------------|
| a new or erased tape (`Input/output error`, the drive says BLANK CHECK) | format it |
| a tape of somebody else, or with data of tbk v3 | change it, or format it if its data may go |
| `its blocks are larger than 64K`, as after a block size benchmark | format it |
| a drive or media error | check the drive first; the tape may hold data |

Making a tape blank again (destroys the data; the chip keeps its fingerprint): stop tbkd, then

```
mt -f /dev/nst0 rewind
sg_raw /dev/nst0 19 00 00 00 00 00      # ERASE(6), short erase
mt -f /dev/nst0 rewind
```

## Tests

None of its own; the format is tested in [UT_Fingerprint](tests/UT_Fingerprint.md).
