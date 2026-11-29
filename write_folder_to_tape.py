#!/usr/bin/env python3
"""
Write a folder to tape: one WriteJob (the fingerprint of the tape is the known one: from its cartridge memory or its first TOC, a tape without one has to be formatted first with
format_tape.py; every file checksummed, rewind, first TOC, every file encrypted with
its own key and written, last TOC, rewind). The passphrase comes from TBKD_PASSPHRASE or is
asked for; with --encryption none there is no passphrase and the TOC is plain. The tape is NOT ejected unless --eject is given.

Example (real LTO drive, the first drive found):
    TBKD_PASSPHRASE=... python3 write_folder_to_tape.py --dir /path/to/folder
"""

import argparse
import getpass
import logging
import os
import sys
import time

from backend.Checksum import ChecksumType
from backend.Encryption import E_Mode
from backend.Fingerprint import Fingerprint
from backend.Log import Log
from backend.Job import EntryState, Job
from backend.TD_Pool import TD_Pool
from backend.WriteJob import WriteJob

CHECKSUM_MAP = {
    "md5": ChecksumType.MD5,
    "sha256": ChecksumType.SHA256,
    "sha512": ChecksumType.SHA512,
    "none": ChecksumType.NONE,
}

ENCRYPTION_MAP = {
    "none": E_Mode.NONE,
    "aes128cbc": E_Mode.AES128CBC,
    "aes256cbc": E_Mode.AES256CBC,
    "aes128ctr": E_Mode.AES128CTR,
    "aes256ctr": E_Mode.AES256CTR,
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dir", required=True, help="Folder to write, sub directories included")
    parser.add_argument("--toc-dir", default="", help="Directory that keeps a copy of the last TOC")
    parser.add_argument("--checksum", choices=sorted(CHECKSUM_MAP), default="sha256")
    parser.add_argument("--encryption", choices=sorted(ENCRYPTION_MAP), default="aes256cbc")
    parser.add_argument("--threads", type=int, default=4, help="Thread limit of the Job queue")
    parser.add_argument("--interval", type=int, default=30, help="Seconds between two lists of the running entries (0: off)")
    parser.add_argument("--eject", action="store_true", help="Eject the tape after a successful write (off by default)")
    return parser.parse_args()


def showRunning(job: WriteJob) -> None:
    """One line of progress and the entries that run now (at most Job.limit of them, plus the one on the drive)."""
    entries = [Job.Get(e) for e in job.entries]
    done: int = sum(e.state in Job.FINISHED for e in entries)
    print(time.strftime("%H:%M:%S") + f" {done}/{len(entries)} entries finished, running:", flush=True)
    for e in entries:
        if e.state is EntryState.RUNNING:
            print("  " + e.command.cmd[:200], flush=True)


def main() -> int:
    args = parse_args()
    Job.KillAtExit()
    unencrypted = args.encryption == "none"
    passphrase = "" if unencrypted else os.environ.get("TBKD_PASSPHRASE") or getpass.getpass("Passphrase for this tape: ")
    Job.limit = args.threads
    Log.setup()      # which Entry started and ended when (domain JOB): the concurrency can be read from it

    pool = TD_Pool()
    drives = pool.drives
    for message in pool.messages:
        print(message, file=sys.stderr)
    if not drives:
        print("[ERROR] No tape drive found", file=sys.stderr)
        return 1
    td = drives[0]

    try:
        fingerprint: str = Fingerprint.of(td)
    except (ValueError, RuntimeError) as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 1
    if not fingerprint:
        print("[ERROR] The tape has no fingerprint. Format it first (this destroys what is on it): python3 format_tape.py", file=sys.stderr)
        return 1
    try:
        job = WriteJob(args.dir, td, passphrase, tocDir=args.toc_dir,
                       checksum=CHECKSUM_MAP[args.checksum], encryption=ENCRYPTION_MAP[args.encryption], eject=args.eject,
                       unencrypted=unencrypted, fingerprint=fingerprint)
        job.queue()
    except (ValueError, SystemError, OSError) as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 1

    print(f"Writing {len(job.folder.files)} files from {args.dir} to {td.id}, tape fingerprint {job.toc.header.fingerprint}")
    while not job.wait(args.interval):
        showRunning(job)
    job.wait()
    print(job)
    Log.get("JOB").log(logging.INFO if job.state == "COMPLETED" else logging.ERROR, "job %s", job.state, extra={"kind": "", "result": job.state})
    return 0 if job.state == "COMPLETED" else 1


if __name__ == "__main__":
    sys.exit(main())
