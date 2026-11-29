import io
import logging
import re
import unittest

# Module imports
from backend.Log import Log

class UT_Log(unittest.TestCase):

    def setUp(self) -> None:
        self.out = io.StringIO()

    def tearDown(self) -> None:
        for old in list(logging.getLogger(Log.ROOT).handlers):
            logging.getLogger(Log.ROOT).removeHandler(old)

    def test_AA_parse(self) -> None:
        "domains and levels of TBKD_LOG, nothing unknown passes"
        self.assertEqual(Log.parse(""), {})
        self.assertEqual(Log.parse("TAPE=DEBUG, REST=warning"), {"TAPE": logging.DEBUG, "REST": logging.WARNING})
        with self.assertRaises(ValueError):
            Log.parse("DISK=DEBUG")
        with self.assertRaises(ValueError):
            Log.parse("TAPE=LOUD")
        with self.assertRaises(ValueError):
            Log.get("DISK")
        print(".A_PARSE")

    def test_AB_journal(self) -> None:
        "under systemd: priority and domain, no time; several lines are several entries"
        Log.setup("", self.out, journal=True)
        Log.get("TAPE").info("nst0: eject requested")
        Log.get("REST").error("first\nsecond")
        self.assertEqual(self.out.getvalue(), "<6>TAPE  nst0: eject requested\n<3>REST  first\n<3>REST  second\n")
        print(".B_JOURNAL")

    def test_AC_terminal(self) -> None:
        "in a terminal: time, level and domain"
        Log.setup("", self.out, journal=False)
        Log.get("JOB").warning("slow")
        self.assertRegex(self.out.getvalue(), r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} WARNING JOB   slow\n$")
        print(".C_TERMINAL")

    def test_AD_levels_per_domain(self) -> None:
        "one domain on DEBUG, another silenced, the rest stays INFO"
        Log.setup("TAPE=DEBUG,REST=ERROR", self.out, journal=True)
        Log.get("TAPE").debug("d")
        Log.get("REST").warning("w")
        Log.get("REST").error("e")
        Log.get("JOB").debug("hidden")
        Log.get("JOB").info("i")
        self.assertEqual(re.findall(r"^<\d>(\w+)\s+(.*)$", self.out.getvalue(), re.M), [("TAPE", "d"), ("REST", "e"), ("JOB", "i")])
        print(".D_LEVELS")

    def test_AE_setup_twice(self) -> None:
        "a second setup does not write every line twice"
        Log.setup("", io.StringIO(), journal=True)
        Log.setup("", self.out, journal=True)
        Log.get("TOC").info("once")
        self.assertEqual(self.out.getvalue(), "<6>TOC   once\n")
        print(".E_TWICE")

if __name__ == '__main__':
    unittest.main()
