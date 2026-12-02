# TD_Pool

`backend/TD_Pool.py`: finds the tape drives of the host.

## Purpose

The backend manages the drives itself: how many, which devices, which serial, which state. `TD_Pool` lists them from
what the kernel publishes and makes one `TapeDrive` per physical drive.

## Design

- **The list starts from the `nst` devices** (`/sys/class/scsi_tape`, else `/dev`). Nothing else is required: the
  `sg` device, wwid, vendor and model are optional.
- **One drive, several paths.** A SAS drive with two cables shows up as two `nst` and two `sg` devices. Devices with
  the same `wwid` (the logical unit id the kernel reads from VPD page 0x83) are one drive; the serial number is not
  used for this.
- **A drive is never hidden.** If it cannot be proven that two paths are one drive (no wwid, or the same wwid with
  another vendor or model), they are listed as two drives with a `[WARNING]`. A duplicate is harmless, a missing
  drive is not. Only a tape with an `sg` but no `nst` device is left out (`[ERROR]`: nothing to write to).
- **One drive costs only itself.** A drive that cannot be set up is an `[ERROR]` in `messages` (logged once) and is
  tried again at the next search.
- **A known drive keeps its object**, and with it its state and entries; a new one is added and reserved.
- **A drive keeps its index in `drives` while the pool lives**: the REST paths name a drive by it. A new drive is added
  at the end, also one that could not be set up before; a drive that is gone leaves `None` (a `[WARNING]`) until it
  is back, set up anew in its old place. A drive is known again by its wwid, without one by its `nst` device.

## How it works

| Member | Effect |
|--------|--------|
| `TD_Pool(sysfs="/sys/class", dev="/dev", driveClass=TapeDrive)` | gathers the drives; the tests hand in a fake sysfs and `FakeTapeDrive` |
| `scan()` | sysfs only, no SCSI command: per drive `key`, `wwid`, `vendor`, `model`, `paths` (`[(nst, sg)]`, natural order) |
| `gatherDrives()` | `scan()` and one `TapeDrive` per drive, created with `reserve=True` |
| `drives`, `messages` | the result of the last search; `None` where a drive is gone |

## Tests

[UT_TD_Pool](../tests/UT_TD_Pool.md).
