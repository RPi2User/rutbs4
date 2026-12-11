# UT_TapeDrive

`tests/UT_TapeDrive.py` tests [TapeDrive](../backend/TapeDrive.md) and [TD_Ioctl](../backend/TD_Ioctl.md). No drive is
asked: `FakeTapeDrive` and faked ioctls.

| Test | Scenario | Why |
|------|----------|-----|
| `A_commands` | the exact command of every step: ioctl calls, `dd` with `iflag=fullblock conv=nocreat` for writes, without `fullblock` and with 64K for reads, the checksum pipe; one queue per drive | each flag is a lesson from the real drive |
| `AB_neverCreatesTheDevice` | with the drive gone, `dd` fails and creates no regular file of its name | it filled memory with a fake `/dev/nst0` once |
| `B_stateIsDerived` | `IDLE`, `QUEUED`, `IDLE`; after a write not at begin of tape, after a rewind at its begin and `ONLINE` | |
| `C_overrideIsATemplate` | a replaced command is a template, every step gets its own | one command per run |
| `D_errorUntilNextGoodStep` | a failed step is `ERROR` with the reason in `error` ("WRITE failed: ...") until the next good one, which clears both | the state alone did not say why |
| `E_asdictIsJson` | JSON with indent | |
| `F_blocksizes` | what is a block size and what is refused (`1K; reboot`, `$(x)`, ...); a TOC is always 64K | the block size comes from a clear text header into a command |
| `G_rewindAnswers` | no tape, busy, anything else: the state of the drive; the next good rewind says `ONLINE`; a `dd` with the same exit code is a plain error | a rewind is the question to the drive |
| `GB_rewindIsACall` | rewind and eject are calls of `TD_Ioctl` in the queue; what the driver refuses is the state; after an eject the cartridge is `UNLOADED` | the drive said `NO_TAPE` until it was asked again |
| `GC_senseOfAnEmptyDrive` | the sense of TEST UNIT READY (as an LTO-3 sends it) tells an empty drive from a loading one | |
| `GC2_log` | what the operator did and what the drive refused is in the log of `TAPE` | |
| `GC3_neverRan` | the steps of an ended job that never ran, and the one that ran and was ended, give no FAILED in the log of `TAPE` and leave the drive `IDLE` | a cancel logged one ERROR per step it removed, after an abort the drive stayed `ERROR` |
| `GD_unloadedAndLoad` | an unloaded cartridge is told from an empty drive and a loading one; `Load()` brings it up | after an eject the cartridge stays in the drive |
| `GE_loadGathersTheTape` | after a load the drive asks what tape it is | |
| `GF_reservation` | the reservation with the machine key: what is sent, what a conflict says, what the drive reports | |
| `GG_noQuestionWhileBusy` | a drive with orders is not asked; an idle one is | a question between two `dd` makes the next one fail with EBUSY |
| `GH_hungDriveIsGivenUp` | a rewind that never returns is `KILLED` at its deadline, the queue goes on, then the state is an error | |
| `GI_poll` | the heartbeat leaves a busy drive alone, reads the chip only for another tape, reserves a free drive again; a released one is not asked at all | |
| `GJ_stepsAreKept` | a rewind that the registry forgot before anybody looked is taken over all the same, once; a failure too, and it stays; a step flushed before it ran is dropped | the heartbeat and a new job list clear the registry |
| `GK_ordersOfTheDrive` | a chip read queued by `CartridgeMemory` is `QUEUED`, then `READ_ATTRIBUTES`; its failure leaves the drive `IDLE` and is the chip's error | the drive refused for orders it did not show; the chip is optional |
| `GL_anotherTape` | a rewind that found no tape is `NO_TAPE` while the drive finds the same; another tape clears it; a tape that looks the same is kept, after `recheck()` it is asked again with its chip | the failure belongs to the tape it was found with |
| `H_ioctlHelper` | exit codes of errno values; rewind also sets variable block mode, eject does not; a file is not a tape | |
| `I_whatIsInTheDrive` | the answers of `MTIOCGET`; no answer is no reason to refuse | |
| `J_hungDrive` | a drive that does not answer does not hang the caller; a busy one keeps what is known | |
| `K_ioctlData` | the layout of `struct mtget` and `sg_io_hdr`, the bytes of the chip commands | the bytes match `sg_write_attr` |
| `L_pipeFailsIfAnyProgramFails` | a failing `openssl` fails the pipe | without `pipefail` a truncated file would look written |
