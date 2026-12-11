# BlockSizeBenchmark

`backend/BlockSizeBenchmark.py`: measures the write rate of a tape for several block sizes and picks one.

## Purpose

The block size decides whether a drive streams at its native rate. The right value depends on the cartridge, not only
on the drive: on the same LTO-3 drive and host one make of tape reached 80 MB/s with 384K, another only 50 MB/s,
where 256K was right. The benchmark measures it per tape. It is meant to be part of the format.

## Design

- **Destructive on purpose.** Every candidate is written from the begin of the tape; there is no guard against a
  tape that holds data. The tape is rewound at the end and never ejected. It loses its leading TOC and must be
  formatted afterwards.
- **Writing is measured, not reading.** In variable block mode the block size is fixed by what is on the tape, and a
  read with a smaller buffer fails, so a read cannot compare block sizes.
- **Incompressible data**: AES-CTR over zeros with a throw-away key. Zeros would be compressed by the drive and show
  a rate that encrypted data never reaches.
- **Long runs, only the middle counts.** Each candidate writes `native_rate × 120 s` (100 MB/s if the rate is unknown).
  The rate is the slope of the per-second progress reports of `dd`, without the first 20 s (spin up, buffer fill) and
  the last 5 s (flush, file mark). A run with fewer than 10 reports in the middle counts as a whole.
- **Candidates**: 128K (the reference and default; HP asks for at least 128 KiB per transfer), 64K, 256K, 384K, 512K,
  1M, 4M (for SAS drives from LTO-8 on; also the limit of an `aic79xx` HBA).
- **A list of its drive** (`Job.DriveCaller()`), as the look at a tape and the format: the drives measure side by
  side. tbkd runs it on request ([Host](Host.md) `benchmark`), queued and answered at once; it asks for nothing.
- **The benchmark keeps its entries** (`steps`, the block size and its `Entry`): `results` and `state` stay when the
  next job of the drive recycles them.
- **The journal names the candidate**: each write affects its block size (`JOB START TAPE WRITE 256K`).
- **A candidate that fails stops nothing.** Every step is a closing step and a write depends only on the rewind
  before it. The driver or HBA refusing a block size leaves that size out.
- **A request ends it** (`cancel(abort)`, [Job](Job.md) `Cancel()`): the candidate that runs and those after it are
  not measured, what was measured stays. A cancel keeps the last rewind, an abort nothing.
- **The rule** (`pick()`):
  1. Nothing measured: 128K, with a note.
  2. Only 64K works: 64K, with a note. Otherwise 64K is ignored.
  3. Every size with at least 90 % of the ideal rate (`TapeType.native_rate`) is good enough; the **smallest** of them
     is taken, being kinder to HBA and driver buffers.
  4. If even the best stays below 90 % of the ideal: a warning ("only xx % of the ideal bandwidth is usable. Is this a
     half height drive or a worn tape?"), and the best measured rate becomes the yardstick. The same yardstick is used
     when the ideal rate is unknown.

## How it works

```python
bench = BlockSizeBenchmark(drive)           # seconds=120, or size=<bytes>, candidates=[...]
bench.queue(); bench.wait()                 # a job of the drive; refuses no tape and a write protected one
bench.results                               # {block size: bytes/s} of the candidates that were measured
bench.blocksize, bench.note                 # "128K", and the warning, if any
BlockSizeBenchmark.pick(results, ideal)     # the rule alone
```

`str(bench)` is the table: block size, state, MiB/s, percent of the ideal rate, and the pick. `state` is `NEW`,
`RUNNING`, then `COMPLETED`, or `FAILED` when no candidate could be measured (no tape, every write refused): `note`
says so and the pick is the default; `CANCELLED` or `ABORTED` when a request ended it. `_asdict()`: `runlist`,
`state`, `drive`, `ideal_mib_s`, `bytes_per_candidate`, `results` (`blocksize`, `id` of its write, `state`, `mib_s`,
`percent_of_ideal`), `blocksize`, `note`, `messages` (as the other jobs: a request that ended it and that the tape
needs a format, or what the first write said when nothing was measured), `steps` (the rewinds and writes, as
`Entry._asdict()`): a candidate that waits shows its rewind there and how far it is.

## Research results

- LTO-3 (IBM TD3): 128K to 1M all reached 77.5 MiB/s in the middle of a 120 s run; the whole run said 75.4 MiB/s,
  and a 30 s run 69.7 MiB/s for every size (about 3 s of fixed cost in it). Hence the long runs and the middle.
- LTO-8 half height (IBM HH8): 276.9 MiB/s with 128K, 256K and 1M alike, 81 % of the full height rate in the table.
  The warning is right for such a drive, and 128K is the pick.

Details and the ideal rates: [research/block-size-benchmark.md](../research/block-size-benchmark.md).

## TODO

- Run it as part of the format and keep the pick: in the TOC header (it is read with that block size) and in the
  chip (proposal `0x080B`). Today the result is only printed; writes use the default of `TapeDrive`.
- The ideal rate of LTO-8 is that of a full height drive; a half height drive always gets the warning.

## Tests

[UT_BlockSizeBenchmark](../tests/UT_BlockSizeBenchmark.md).
