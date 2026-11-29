#!/usr/bin/env python3
"""
The journal of a write or restore (the START / END lines of `Job.logger`) as a Mermaid Gantt chart for the documentation.

The time starts at 00:00:00 with the first line, and the file names are replaced by numbers (in the order they appear), so
the chart can be published. TAPE is what the drive did, CPU what ran next to it: where the bars overlap, it ran at the same time.

    python3 journal_to_gantt.py write.log --title "50 GiB, 2 threads" > chart.md

The system commands (reading the cartridge memory) are left out.
"""
import argparse
import re
import sys
from typing import Dict, List, Tuple

LINE = re.compile(r"^(\d\d):(\d\d):(\d\d)\.(\d{3}) (START|END)\s+(TAPE|CPU)\s+(.*)$")
END = re.compile(r"^(COMPLETED|FAILED|KILLED)\s+[\d.]+s (.*)$")
PHASES = {"CKSUM_CALC": "checksum", "VALIDATING": "validate", "WRITE": "write", "READ": "read"}


def parse(lines: List[str]) -> List[Tuple[float, str, str, str, str]]:
    "(seconds since the first line, START or END, TAPE or CPU, name, how it ended)"
    out: List[Tuple[float, str, str, str, str]] = []
    first: float | None = None
    last: float = 0.0
    day: float = 0.0
    for line in lines:
        found = LINE.match(line.rstrip("\n"))
        if not found:
            continue
        h, m, s, ms, what, kind, rest = found.groups()
        seconds: float = int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000
        if first is None:
            first = seconds
        if seconds + day < last:
            day += 86400            # past midnight
        last = seconds + day
        result: str = ""
        if what == "END":
            ended = END.match(rest)
            if not ended:
                continue
            result, rest = ended.groups()
        if rest.startswith("TD_Ioctl.readAttributes"):
            continue
        out.append((last - first, what, kind, rest, result))
    return out


def label(name: str, numbers: Dict[str, int]) -> str:
    "`WRITE d01/x.bin` -> `write file 1`, the name of a file never leaves"
    phase, _, path = name.partition(" ")
    if phase in PHASES and path and path not in ("first TOC", "last TOC"):
        return PHASES[phase] + " file " + str(numbers.setdefault(path, len(numbers) + 1))
    return name.replace(":", " ").lower()


def clock(seconds: float) -> str:
    whole: int = int(seconds)
    return "%02d:%02d:%02d" % (whole // 3600, whole % 3600 // 60, whole % 60)


def chart(events: List[Tuple[float, str, str, str, str]], title: str) -> str:
    numbers: Dict[str, int] = {}
    running: Dict[str, List[Tuple[float, str]]] = {}
    bars: Dict[str, List[Tuple[float, float, str, str]]] = {"TAPE": [], "CPU": []}
    for at, what, kind, name, result in events:
        text: str = label(name, numbers)
        if what == "START":
            running.setdefault(name, []).append((at, text))
        elif running.get(name):
            start, text = running[name].pop(0)
            bars[kind].append((start, max(at, start + 1), text, result))

    out: List[str] = ["```mermaid", "gantt", "    title " + title, "    dateFormat HH:mm:ss", "    axisFormat %H:%M"]
    for kind in ("TAPE", "CPU"):
        out.append("    section " + kind)
        for start, end, text, result in sorted(bars[kind]):
            out.append("    " + text + " :" + ("crit, " if result != "COMPLETED" else "") + clock(start) + ", " + clock(end))
    out.append("```")
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description="The journal of a job as a Mermaid Gantt chart, time from 00:00:00, file names as numbers.")
    parser.add_argument("log", help="The output of write_folder_to_tape.py or read_tape_to_folder.py")
    parser.add_argument("--title", default="Concurrency", help="Title of the chart")
    args = parser.parse_args()
    with open(args.log) as f:
        events = parse(f.readlines())
    if not events:
        print("[ERROR] No journal lines in " + args.log, file=sys.stderr)
        return 1
    print(chart(events, args.title))
    return 0


if __name__ == "__main__":
    sys.exit(main())
