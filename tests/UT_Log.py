import io
import json
import logging
import re
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

# Module imports
from backend.Log import JobRef, Log, LogEntry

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
        Log.get("TAPE").info(LogEntry("EJECT", "nst0", state="QUEUED"))
        Log.get("REST").error(LogEntry("HEARTBEAT", state="FAILED", details=("first\nsecond",)))
        under: str = "<3>REST  " + " " * 29
        self.assertEqual(self.out.getvalue(), "<6>TAPE  " + "EJECT QUEUED".ljust(29) + "nst0\n<3>REST  HEARTBEAT FAILED\n" +
                         under + "first\n" + under + "second\n")
        print(".B_JOURNAL")

    def test_AC_terminal(self) -> None:
        "in a terminal: time, level and domain"
        Log.setup("", self.out, journal=False)
        Log.get("JOB").warning(LogEntry("SLOW"))
        self.assertRegex(self.out.getvalue(), r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} WARNING JOB   SLOW\n$")
        print(".C_TERMINAL")

    def test_AD_levels_per_domain(self) -> None:
        "one domain on DEBUG, another silenced, the rest stays INFO"
        Log.setup("TAPE=DEBUG,REST=ERROR", self.out, journal=True)
        Log.get("TAPE").debug(LogEntry("d"))
        Log.get("REST").warning(LogEntry("w"))
        Log.get("REST").error(LogEntry("e"))
        Log.get("JOB").debug(LogEntry("hidden"))
        Log.get("JOB").info(LogEntry("i"))
        self.assertEqual(re.findall(r"^<\d>(\w+)\s+(.*)$", self.out.getvalue(), re.M), [("TAPE", "d"), ("REST", "e"), ("JOB", "i")])
        print(".D_LEVELS")

    def test_AE_setup_twice(self) -> None:
        "a second setup does not write every line twice"
        Log.setup("", io.StringIO(), journal=True)
        Log.setup("", self.out, journal=True)
        Log.get("TOC").info(LogEntry("once"))
        self.assertEqual(self.out.getvalue(), "<6>TOC   once\n")
        print(".E_TWICE")

    def test_AF_remote(self) -> None:
        "every entry is also sent to the log service; the program ends after the last one was sent; no service is no problem"
        got: list = []

        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(204)
                self.end_headers()
            def log_message(self, *args) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            Log.setup("TAPE=DEBUG", self.out, journal=True, remote="http://127.0.0.1:%d/log" % server.server_address[1])
            Log.get("TAPE").debug(LogEntry("d"))
            Log.get("JOB").debug(LogEntry("hidden"))
            Log.get("JOB").error(LogEntry("e", details=("f",)))
            Log.setup("", self.out, journal=True)                          # stops the sender: all is sent before it returns
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(got, [{"domain": "TAPE", "level": "DEBUG", "action": "d"},
                               {"domain": "JOB", "level": "ERROR", "action": "e", "details": ["f"]}])
        self.assertEqual(self.out.getvalue(), "<7>TAPE  d\n<3>JOB   e\n<3>JOB   " + " " * 29 + "f\n")

        Log.setup("", self.out, journal=True, remote="http://127.0.0.1:9/log")      # nobody listens there
        Log.get("TOC").info(LogEntry("lost"))
        Log.setup("", self.out, journal=True)
        self.assertTrue(self.out.getvalue().endswith("<6>TOC   lost\n"))
        print(".F_REMOTE")

    def test_AG_color(self) -> None:
        "in a terminal TAPE, CPU and the result of an Entry have colours; a file and the journal have none"
        Log.setup("", self.out, journal=False, color=True)
        def step(action: str, affects: str, kind: str, state: str) -> LogEntry:
            return LogEntry(action, affects, event="END", state=state, elapsed_ms=1000, job=JobRef("1", "", kind))

        Log.get("JOB").info(step("WRITE", "f.bin", "TAPE", "COMPLETED"))
        Log.get("JOB").error(step("CKSUM_CALC", "COMPLETED.bin", "CPU", "FAILED"))
        first, second = self.out.getvalue().splitlines()
        self.assertIn("END   \033[1;36mTAPE\033[0m \033[1;32mCOMPLETED\033[0m    1.0s WRITE f.bin", first)    # cyan and green
        self.assertIn("\033[1;31mERROR\033[0m", second)
        self.assertIn("\033[1;35mCPU\033[0m  \033[1;31mFAILED\033[0m", second)                              # magenta and red
        self.assertTrue(second.endswith("COMPLETED.bin"))                                                      # only the first word is painted

        for journal, color in ((False, False), (True, True)):
            self.out.truncate(0)
            self.out.seek(0)
            Log.setup("", self.out, journal=journal, color=color)
            Log.get("JOB").error(step("WRITE", "x", "TAPE", "FAILED"))
            self.assertNotIn("\033", self.out.getvalue())
        self.out.truncate(0)
        self.out.seek(0)
        Log.setup("", self.out, journal=False)                                  # a StringIO is no terminal
        Log.get("JOB").error(LogEntry("x"))
        self.assertNotIn("\033", self.out.getvalue())
        print(".G_COLOR")

    def test_AH_entries(self) -> None:
        "the newest entries are kept as dicts without prefix and colour, numbered; `after` gives only the later ones"
        Log.setup("", self.out, journal=False, color=True)
        Log.get("JOB").debug(LogEntry("hidden"))
        Log.get("JOB").info(LogEntry("FINISHED", "x", state="COMPLETED"))
        try:
            raise RuntimeError("broken")
        except RuntimeError:
            Log.get("REST").exception("a\nb")
        first, second = Log.entries()
        self.assertEqual(sorted(first), ["action", "affects", "domain", "level", "number", "state", "time"])
        self.assertEqual((first["domain"], first["level"], first["action"], first["state"]), ("JOB", "INFO", "FINISHED", "COMPLETED"))
        self.assertRegex(first["time"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}[+-]\d\d:\d\d$")
        self.assertEqual((second["action"], second["details"]), ("MESSAGE", ["a\nb"]))        # a plain text, as Flask writes it
        self.assertTrue(second["traceback"].startswith("Traceback"), second["traceback"])
        self.assertTrue(second["traceback"].endswith("RuntimeError: broken"), second["traceback"])
        self.assertEqual(second["number"], first["number"] + 1)
        self.assertEqual(Log.entries(first["number"]), [second])
        self.assertEqual(Log.entries(second["number"]), [])

        with mock.patch.object(Log, "KEPT", 2):
            time.sleep(0.01)                                        # a restart is never this fast
            Log.setup("", self.out, journal=True)
        for text in ("one", "two", "three"):
            Log.get("TOC").info(LogEntry(text))
        self.assertEqual([e["action"] for e in Log.entries()], ["two", "three"])
        self.assertGreater(Log.entries()[0]["number"], second["number"])      # they go on growing after a new start
        print(".H_ENTRIES")

    def test_AI_entry(self) -> None:
        "the text is made from the fields; the dict leaves out what says nothing and makes the same entry again"
        step = LogEntry("WRITE", "d/a file.bin", event="END", state="FAILED", elapsed_ms=0, job=JobRef("1", "nst0", "TAPE"),
                        exit_code=1, details=("no space",), stderr="dd: error")
        under: str = "\n" + " " * 29
        self.assertEqual(str(step), "END   TAPE FAILED       0.0s WRITE d/a file.bin" +
                         under + "exit code 1" + under + "no space" + under + "STDERR: dd: error")
        self.assertEqual(str(LogEntry("WRITE", "f", event="START", state="RUNNING", job=JobRef("1", "", "CPU"))),
                         "START CPU".ljust(29) + "WRITE f")
        change = LogEntry("CHANGE", "nst0", change=("NO_TAPE", "ONLINE"))
        self.assertEqual(str(change), "NO_TAPE -> ONLINE".ljust(29) + "nst0")
        self.assertEqual(str(LogEntry("DRIVE", "nst0", change=("IDLE", "QUEUED"))), "DRIVE IDLE -> QUEUED".ljust(29) + "nst0")
        self.assertEqual(str(LogEntry("GET", "/host", status=200, elapsed_ms=3)), "GET -> 200 (3 ms)".ljust(29) + "/host")
        self.assertEqual(str(LogEntry("A" * 40, "b")), "A" * 40 + " b")                       # a long one still keeps them apart
        self.assertEqual(change._asdict(), {"action": "CHANGE", "affects": "nst0", "change": {"from": "NO_TAPE", "to": "ONLINE"}})
        self.assertEqual(step._asdict()["elapsed_ms"], 0)                                     # 0 says something
        for entry in (step, change):
            self.assertEqual(LogEntry.of(json.loads(json.dumps(entry._asdict()))), entry)
        for bad in ({}, {"action": ""}, {"action": 1}, {"action": "x", "job": 1}, {"action": "x", "change": {"from": "a"}},
                    {"action": "x", "job": {"id": "1"}}, {"action": "x", "elapsed_ms": "1"}, {"action": "x", "details": "y"}):
            with self.assertRaises(ValueError, msg=bad):
                LogEntry.of(bad)
        print(".I_ENTRY")

if __name__ == '__main__':
    unittest.main()
