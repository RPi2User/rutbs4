#!/usr/bin/env python3
"""
Block size benchmark of the tape in the first drive: for each candidate the tape is rewound and incompressible test
data is written from its begin. The tape is OVERWRITTEN on purpose, NOT ejected, and needs a format afterwards.
Prints the table and the block size to use.

Example:
    python3 benchmark_tape.py
"""

import argparse
import sys

from backend.BlockSizeBenchmark import BlockSizeBenchmark
from backend.Job import Job
from backend.TD_Pool import TD_Pool


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seconds", type=int, default=BlockSizeBenchmark.SECONDS, help="Duration of one candidate at the ideal rate")
    parser.add_argument("--size", type=int, default=0, help="Bytes per candidate instead of --seconds")
    parser.add_argument("--blocksizes", default="", help="Comma separated candidates in KiB, e.g. 128,384,512 (default: all)")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    Job.KillAtExit()

    pool = TD_Pool()
    drives = pool.drives
    for message in pool.messages:
        print(message, file=sys.stderr)
    if not drives:
        print("[ERROR] No tape drive found", file=sys.stderr)
        return 1
    td = drives[0]

    candidates = [int(n) * 1024 for n in args.blocksizes.split(",")] if args.blocksizes else None
    try:
        bench = BlockSizeBenchmark(td, args.seconds, args.size, candidates)
        bench.queue()
    except ValueError as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 1

    print(f"Writing {bench.size} bytes per block size to {td.id}, {len(bench.candidates)} candidates, the tape is overwritten")
    bench.wait()
    print(bench)
    if bench.note:
        print(f"[WARNING] {bench.note}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
