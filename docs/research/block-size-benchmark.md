# Block size measurements

The measurements behind the rule of [BlockSizeBenchmark](../backend/BlockSizeBenchmark.md).

## Observations

- **The block size belongs to the cartridge.** On the same LTO-3 drive and host, one make of tape reached its full
  80 MB/s with 384K, another make only 50 MB/s, where 256K was right (operator's experience).
- **Short runs mislead.** On the LTO-3 (IBM TD3) a 30 s run said 69.7 MiB/s for every block size: about 3 s of fixed
  time (spin up, buffer fill, file mark, flush) were in it. A 120 s run said 75.4 MiB/s as a whole and 77.5 MiB/s in
  its middle, with every candidate from 128K to 1M. Hence 120 s per candidate, and only the middle counts (without the
  first 20 s and the last 5 s).
- **128K costs nothing.** On the LTO-3, 128K was as fast as 256K, 384K, 512K and 1M. Measured example: 128K 71.2,
  192K 70.9, 256K 75, 384K 75, 512K 72, 1024K 65.9 MiB/s; the limit at 90 % of 76.3 MiB/s is 68.7 MiB/s, so 128K is
  the smallest size above it.
- **Half height LTO-8** (IBM HH8, 45 s per candidate, incompressible data): 276.9 MiB/s (290 MB/s) with 128K, 256K
  and 1M alike, 81 % of the full height rate of the table. Its nominal rate is 300 MB/s.
- **HBA limits.** On an `aic79xx` a `dd` buffer of 4M works, 8M fails with EBUSY.
- `dd` reading from a pipe needs `iflag=fullblock`, or short reads become short tape blocks and the numbers mean
  nothing.

## Ideal transfer rate

Native (uncompressed) rate from the LTO specification, `TapeType.native_rate`. A result near it means the block size
is not the limit; a result far below points to host, HBA, cable, or a half height drive.

| LTO | MB/s | MiB/s |
|-----|------|-------|
| 1 | 15 | 14.3 |
| 2 | 40 | 38.1 |
| 3 | 80 | 76.3 |
| 4 | 120 | 114.4 |
| 5 | 140 | 133.5 |
| 6 | 160 | 152.6 |
| 7 | 300 | 286.1 |
| 8 | 360 | 343.3 |
| 9 | 400 | 381.5 |
| 10 | 400 | 381.5 |
