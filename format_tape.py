#!/usr/bin/env python3
"""
Format a tape: it gets a NEW fingerprint, for good. A write never makes one, it uses the known one; only this does.
The fingerprint goes into the cartridge memory, or, if the chip does not take it, into a TOC at the begin of the tape,
which DESTROYS what is on the tape. Asks before it does that, unless --yes is given. The tape is rewound and NOT ejected.

Example (real LTO drive, the first drive found):
    python3 format_tape.py --spool /stornvme
"""

import argparse
import sys

from backend.Fingerprint import Fingerprint
from backend.Job import Job
from backend.TD_Pool import TD_Pool


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--spool", required=True, help="Mount point for the spool (the TOC of a tape without a usable chip is made there)")
    parser.add_argument("--yes", action="store_true", help="Do not ask")
    args = parser.parse_args()
    Job.KillAtExit()

    pool = TD_Pool()
    for message in pool.messages:
        print(message, file=sys.stderr)
    if not pool.drives:
        print("[ERROR] No tape drive found", file=sys.stderr)
        return 1
    td = pool.drives[0]

    try:
        known: str = Fingerprint.of(td, args.spool)
        print(f"Tape in {td.id}: " + (f"fingerprint {known}" if known else "no fingerprint"))
        if not args.yes and input("Format it, with a NEW fingerprint (the old one and, on a tape without a chip, the data are lost)? [yes/N] ") != "yes":
            return 1
        print(f"New fingerprint: {Fingerprint.format(td, args.spool)}")
    except (ValueError, RuntimeError) as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
