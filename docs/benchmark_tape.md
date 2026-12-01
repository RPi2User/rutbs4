# benchmark_tape

`benchmark_tape.py`: runs the [BlockSizeBenchmark](backend/BlockSizeBenchmark.md) on the tape in the first drive.

## How it works

```
python3 benchmark_tape.py [--seconds 120] [--size BYTES] [--blocksizes 128,256,384]
```

`--seconds` sets the amount per candidate at the ideal rate, `--size` sets it in bytes, `--blocksizes` the candidates
in KiB. It prints the table and the pick, and the warning on stderr. Nothing is stored.

**The tape is overwritten from its begin**, rewound and not ejected. It needs a format afterwards.

## Tests

None of its own; see [UT_BlockSizeBenchmark](tests/UT_BlockSizeBenchmark.md).
