# UT_TD_Pool

`tests/UT_TD_Pool.py` tests [TD_Pool](../backend/TD_Pool.md) on a fake sysfs like that of a host with a dual-ported
LTO drive. No SCSI command is sent.

| Test | Scenario | Why |
|------|----------|-----|
| `A_samewwidIsOneDrive` | two devices with one wwid are one drive with two paths, in natural order | the LTO-8 on two SAS cables |
| `B_nothingIsHidden` | no wwid, or one wwid with another model: listed separately with a warning; only a tape without `nst` device is left out; disks are ignored | a duplicate is harmless, a missing drive is not |
| `C_gatherDrives` | one `TapeDrive` per drive, the same id on every path | one queue per physical drive |
| `D_driveReadsItsWwid` | a drive reads its wwid from sysfs | |
| `E_onlyNst` | without `sg` devices and without sysfs the `nst` devices are still listed | the minimal interface |
| `F_gatherKeepsKnownDrives` | a new drive is added at the end, a known one keeps its object; a gone one leaves `None` and a warning, back it is set up anew in its place | the state of a drive survives the heartbeat; the REST paths name a drive by its index |
| `G_reservedBeforeTheTapeIsAsked` | the reservation comes before the tape is asked | asking the tape queues the chip read, and a drive with orders is not asked: the reservation would never happen |
| `H_oneDriveCostsOnlyItself` | a drive that cannot be set up is an error in `messages`, the others are listed, it is tried again and then added at the end | the others keep their index |
