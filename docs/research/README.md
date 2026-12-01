# Research

Measurements and investigations behind the design. The documents of the modules state the results; this directory
holds how they were found.

| Document | Content |
|----------|---------|
| [st-driver.md](st-driver.md) | How the Linux `st` driver and two LTO drives behave: end of data, block sizes, `dd` flags, sense, busy, reservation |
| [blank-tape.md](blank-tape.md) | What a new or erased cartridge answers, and why `dd` cannot read it |
| [block-size-benchmark.md](block-size-benchmark.md) | Write rates per block size on LTO-3 and LTO-8, ideal rates per generation |
| [concurrency.md](concurrency.md) | Write and restore of 50 GiB on LTO-3 and LTO-8 with 2 and 4 threads, as Gantt charts; what the source must deliver |
| [hardware-verification.md](hardware-verification.md) | What was checked on the real drives |
| [scsi_states.txt](scsi_states.txt) | Raw `sg_inq` / `sg_modes` output of three drives with no tape, a tape, a write protected tape |
| [toc-slim-proposal/](toc-slim-proposal/README.md) | A smaller TOC, not implemented |

Test hardware: IBM ULTRIUM-TD3 (LTO-3) on an Adaptec 39320A (`aic79xx`, parallel SCSI); IBM ULT3580-HH8 (LTO-8 half
height, SAS, two paths, wwid `naa.50050763121a839e`).
