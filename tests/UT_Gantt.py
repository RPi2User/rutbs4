import unittest

import journal_to_gantt as gantt


class UT_Gantt(unittest.TestCase):

    """
    The journal of a job as a Gantt chart: the time starts at 0, a file name never reaches the chart, a failed step is marked.
    """

    LOG = """[WARNING] something else
2026-11-29 23:59:58.000 INFO    JOB   START SYS  TD_Ioctl.readAttributes('/dev/nst0')
2026-11-29 23:59:58.050 INFO    JOB   START CPU                    CKSUM_CALC secret/name.bin
2026-11-29 23:59:58.100 INFO    JOB   START TAPE                   WRITE first TOC
2026-11-29 23:59:59.500 INFO    JOB   END   TAPE COMPLETED    1.4s WRITE first TOC
2026-11-29 23:59:59.600 INFO    JOB   START TAPE                   REWIND naa.secretdrive
2026-11-29 23:59:59.700 INFO    JOB   END   TAPE COMPLETED    0.1s REWIND naa.secretdrive
2026-11-30 00:00:10.000 INFO    JOB   END   CPU  COMPLETED   11.9s CKSUM_CALC secret/name.bin
2026-11-30 00:00:10.100 INFO    JOB   START TAPE                   WRITE secret/name.bin
2026-11-30 00:00:20.000 ERROR   JOB   END   TAPE FAILED       9.9s WRITE secret/name.bin
2026-11-30 00:00:20.000 ERROR   JOB                                exit code 1
"""

    JOURNALCTL = """2026-11-29T23:59:58.050001+01:00 host tbkd[1]: JOB   START CPU                    CKSUM_CALC a.bin
2026-11-30T00:00:10.050001+01:00 host tbkd[1]: JOB   END   CPU  COMPLETED   12.0s CKSUM_CALC a.bin
2026-11-30T00:00:10.060000+01:00 host tbkd[1]: TAPE  nst0: not a journal line of the job
"""

    def test_A_chart(self) -> None:
        text: str = gantt.chart(gantt.parse(self.LOG.splitlines()), "t")
        self.assertIn("title t", text)
        self.assertNotIn("secret", text)                                  # the name of a file never leaves
        self.assertNotIn("readAttributes", text)                          # system commands are left out
        self.assertIn("    rewind :", text)                               # what a drive does, without its id
        self.assertIn("write first toc :00:00:00, 00:00:01", text)        # the time starts at 0
        self.assertIn("checksum file 1 :00:00:00, 00:00:11", text)        # it began before midnight (the date is in the line)
        self.assertIn("write file 1 :crit, 00:00:12, 00:00:21", text)     # failed: marked
        print("A_CHART")

    RESTORE = """2026-12-01 10:00:00.000 INFO    JOB   START TAPE                   READ a.bin
2026-12-01 10:00:10.000 INFO    JOB   END   TAPE COMPLETED   10.0s READ a.bin
2026-12-01 10:00:10.000 INFO    JOB   START TAPE                   READ b.bin
2026-12-01 10:00:20.000 INFO    JOB   END   TAPE COMPLETED   10.0s READ b.bin
2026-12-01 10:00:20.000 INFO    JOB   START TAPE                   READ last TOC
2026-12-01 10:00:21.000 INFO    JOB   END   TAPE COMPLETED    1.0s READ last TOC
2026-12-01 10:00:21.000 INFO    JOB   START CPU                    VALIDATING a.bin
2026-12-01 10:00:21.000 INFO    JOB   START CPU                    VALIDATING b.bin
2026-12-01 10:00:21.010 INFO    JOB   END   CPU  COMPLETED    0.0s VALIDATING a.bin
2026-12-01 10:00:21.020 ERROR   JOB   END   CPU  FAILED       0.0s VALIDATING b.bin
"""

    def test_C_restore(self) -> None:
        "a read that made the checksum says so; the compares after the trailing TOC are one bar, marked if one failed"
        text: str = gantt.chart(gantt.parse(self.RESTORE.splitlines()), "t")
        self.assertIn("read+checksum file 1 :00:00:00, 00:00:10", text)
        self.assertIn("read+checksum file 2 :00:00:10, 00:00:20", text)
        self.assertIn("read last toc :", text)
        self.assertEqual(text.count("compare checksums"), 1)
        self.assertIn("compare checksums :crit, 00:00:21, 00:00:22", text)

    def test_B_journalctl(self) -> None:
        "the output of journalctl -o short-iso-precise is read as well, only the lines of the domain JOB"
        events = gantt.parse(self.JOURNALCTL.splitlines())
        self.assertEqual(len(events), 2)
        self.assertEqual(events[1][0], 12.0)
        print("B_JOURNALCTL")


if __name__ == "__main__":
    unittest.main()
