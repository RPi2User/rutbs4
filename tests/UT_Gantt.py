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

    def test_B_journalctl(self) -> None:
        "the output of journalctl -o short-iso-precise is read as well, only the lines of the domain JOB"
        events = gantt.parse(self.JOURNALCTL.splitlines())
        self.assertEqual(len(events), 2)
        self.assertEqual(events[1][0], 12.0)
        print("B_JOURNALCTL")


if __name__ == "__main__":
    unittest.main()
