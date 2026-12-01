#!/usr/bin/env python3
"""
Format a tape: it gets a NEW fingerprint, for good, in a TOC with state BLANK at the begin of the tape, which DESTROYS
what is on the tape. The cartridge memory gets the same one, a tape is only used if both match. Only a formatted tape can be written.
Asks before it does that, unless --yes is given. The tape is rewound and NOT ejected.

Example (real LTO drive, the first drive found):
    python3 format_tape.py
"""

import argparse
import sys

from backend.Fingerprint import Fingerprint
from backend.Job import Job
from backend.TD_Pool import TD_Pool


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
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
        try:
            print(f"Tape in {td.id}: fingerprint {Fingerprint.of(td)}")
        except ValueError as e:         # that is what a format is for; the operator sees why before the question
            print(f"Tape in {td.id}: {e}")
        if not args.yes and input("Format it, with a NEW fingerprint (EVERYTHING on the tape is lost)? [yes/N] ") != "yes":
            return 1
        print(f"New fingerprint: {Fingerprint.format(td)}")
    except (ValueError, RuntimeError) as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
