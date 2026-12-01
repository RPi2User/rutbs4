#!/usr/bin/env python3
"""
The journal of a write or restore (the `JOB  START` / `JOB  END` lines of `Log`) as a Mermaid Gantt chart for the documentation.

The time starts at 00:00:00 with the first line, and the file names are replaced by numbers (in the order they appear), so
the chart can be published. TAPE is what the drive did, CPU what ran next to it: where the bars overlap, it ran at the same time.

    python3 write_folder_to_tape.py --dir ... 2> write.log
    python3 journal_to_gantt.py write.log --title "50 GiB, 2 threads" > chart.md

The lines are those of a terminal (`2026-11-29 14:02:31.482 INFO    JOB   START TAPE ...`) or of
`journalctl -u <unit> -o short-iso-precise`. Other lines are ignored.

The system commands (`SYS`, reading the cartridge memory) are left out. A restore reads a file and makes its checksum in
one pipe (`read+checksum file n`); the compares after the trailing TOC are drawn as one bar.
"""
import argparse
import re
import sys
from datetime import datetime
from typing import Dict, List, Set, Tuple

STAMP = re.compile(r"^(\d{4})-(\d\d)-(\d\d)[ T](\d\d):(\d\d):(\d\d)(?:\.(\d+))?")
LINE = re.compile(r"\bJOB\s+(START|END)\s+(TAPE|CPU)\s+(.*)$")
END = re.compile(r"^(COMPLETED|FAILED|KILLED)\s+[\d.]+s (.*)$")
PHASES = {"CKSUM_CALC": "checksum", "WRITE": "write", "READ": "read"}
COMPARE = "compare checksums"


def parse(lines: List[str]) -> List[Tuple[float, str, str, str, str]]:
    "(seconds since the first line, START or END, TAPE or CPU, name, how it ended)"
    out: List[Tuple[float, str, str, str, str]] = []
    first: datetime | None = None
    for line in lines:
        found = LINE.search(line.rstrip("\n"))
        stamp = STAMP.match(line)
        if not found or not stamp:
            continue
        year, month, day, h, m, s, fraction = stamp.groups()
        when: datetime = datetime(int(year), int(month), int(day), int(h), int(m), int(s), int(((fraction or "0") + "000000")[:6]))
        if first is None:
            first = when
        what, kind, rest = found.groups()
        result: str = ""
        if what == "END":
            ended = END.match(rest)
            if not ended:
                continue
            result, rest = ended.groups()
        out.append(((when - first).total_seconds(), what, kind, rest, result))
    return out


def label(name: str, numbers: Dict[str, int], summed: Set[str] = frozenset()) -> str:
    """
    `WRITE d01/x.bin` -> `write file 1`, the name of a file never leaves, nor that of a drive or a command. A file in
    `summed` is compared after the trailing TOC: its read made the checksum.
    """
    action, _, affects = name.partition(" ")
    if affects in ("first TOC", "last TOC"):
        return name.lower()
    if action == "VALIDATING":
        return COMPARE
    if action in PHASES and affects:
        phase: str = "read+checksum" if action == "READ" and affects in summed else PHASES[action]
        return phase + " file " + str(numbers.setdefault(affects, len(numbers) + 1))
    return action.lower()


def clock(seconds: float) -> str:
    whole: int = int(seconds)
    return "%02d:%02d:%02d" % (whole // 3600, whole % 3600 // 60, whole % 60)


def chart(events: List[Tuple[float, str, str, str, str]], title: str) -> str:
    numbers: Dict[str, int] = {}
    summed: Set[str] = {name.partition(" ")[2] for _, _, _, name, _ in events if name.startswith("VALIDATING ")}
    running: Dict[str, List[Tuple[float, str]]] = {}
    bars: Dict[str, List[Tuple[float, float, str, str]]] = {"TAPE": [], "CPU": []}
    for at, what, kind, name, result in events:
        text: str = label(name, numbers, summed)
        if what == "START":
            running.setdefault(name, []).append((at, text))
        elif running.get(name):
            start, text = running[name].pop(0)
            bars[kind].append((start, max(at, start + 1), text, result))
    compares = [bar for bar in bars["CPU"] if bar[2] == COMPARE]
    if compares:            # one step for the reader: they all wait for the trailing TOC
        bars["CPU"] = [bar for bar in bars["CPU"] if bar[2] != COMPARE] + [(
            min(b[0] for b in compares), max(b[1] for b in compares), COMPARE,
            "COMPLETED" if all(b[3] == "COMPLETED" for b in compares) else "FAILED")]

    out: List[str] = ["```mermaid", "gantt", "    title " + title, "    dateFormat HH:mm:ss", "    axisFormat %H:%M"]
    for kind in ("TAPE", "CPU"):
        out.append("    section " + kind)
        for start, end, text, result in sorted(bars[kind]):
            out.append("    " + text + " :" + ("crit, " if result != "COMPLETED" else "") + clock(start) + ", " + clock(end))
    out.append("```")
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description="The journal of a job as a Mermaid Gantt chart, time from 00:00:00, file names as numbers.")
    parser.add_argument("log", help="The STDERR of write_folder_to_tape.py or read_tape_to_folder.py, or the output of journalctl -o short-iso-precise")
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
