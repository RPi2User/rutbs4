import unittest

import journal_to_gantt as gantt


class UT_Gantt(unittest.TestCase):

    """
    The journal of a job as a Gantt chart: the time starts at 0, a file name never reaches the chart, a failed step is marked.
    """

    LOG = """[WARNING] something else
23:59:58.000 START TAPE                   TD_Ioctl.readAttributes('/dev/nst0')
23:59:58.050 START CPU                    CKSUM_CALC secret/name.bin
23:59:58.100 START TAPE                   WRITE first TOC
23:59:59.500 END   TAPE COMPLETED    1.4s WRITE first TOC
00:00:10.000 END   CPU  COMPLETED   11.9s CKSUM_CALC secret/name.bin
00:00:10.100 START TAPE                   WRITE secret/name.bin
00:00:20.000 END   TAPE FAILED       9.9s WRITE secret/name.bin
"""

    def test_A_chart(self) -> None:
        text: str = gantt.chart(gantt.parse(self.LOG.splitlines()), "t")
        self.assertIn("title t", text)
        self.assertNotIn("secret", text)                                  # the name of a file never leaves
        self.assertNotIn("readAttributes", text)                          # system commands are left out
        self.assertIn("write first toc :00:00:00, 00:00:01", text)        # the time starts at 0
        self.assertIn("checksum file 1 :00:00:00, 00:00:12", text)        # it began before midnight
        self.assertIn("write file 1 :crit, 00:00:12, 00:00:22", text)     # failed: marked
        print("A_CHART")


if __name__ == "__main__":
    unittest.main()
