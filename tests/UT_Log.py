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
            Log.get("TAPE").debug("d")
            Log.get("JOB").debug("hidden")
            Log.get("JOB").error("e\nf")
            Log.setup("", self.out, journal=True)                          # stops the sender: all is sent before it returns
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(got, [{"domain": "TAPE", "level": "DEBUG", "message": "d"}, {"domain": "JOB", "level": "ERROR", "message": "e\nf"}])
        self.assertEqual(self.out.getvalue(), "<7>TAPE  d\n<3>JOB   e\n<3>JOB   f\n")

        Log.setup("", self.out, journal=True, remote="http://127.0.0.1:9/log")      # nobody listens there
        Log.get("TOC").info("lost")
        Log.setup("", self.out, journal=True)
        self.assertTrue(self.out.getvalue().endswith("<6>TOC   lost\n"))
        print(".F_REMOTE")

    def test_AG_color(self) -> None:
        "in a terminal TAPE, CPU and the result of an Entry have colours; a file and the journal have none"
        Log.setup("", self.out, journal=False, color=True)
        Log.get("JOB").info("WRITE f.bin", extra={"job": {"event": "END", "kind": "TAPE", "state": "COMPLETED", "elapsed_ms": 1000}})
        Log.get("JOB").error("CKSUM_CALC COMPLETED.bin", extra={"job": {"event": "END", "kind": "CPU", "state": "FAILED", "elapsed_ms": 1000}})
        first, second = self.out.getvalue().splitlines()
        self.assertIn("END   \033[1;36mTAPE\033[0m \033[1;32mCOMPLETED\033[0m    1.0s WRITE f.bin", first)    # cyan and green
        self.assertIn("\033[1;31mERROR\033[0m", second)
        self.assertIn("\033[1;35mCPU\033[0m  \033[1;31mFAILED\033[0m", second)                              # magenta and red
        self.assertTrue(second.endswith("COMPLETED.bin"))                                                      # only the first word is painted

        for journal, color in ((False, False), (True, True)):
            self.out.truncate(0)
            self.out.seek(0)
            Log.setup("", self.out, journal=journal, color=color)
            Log.get("JOB").error("x", extra={"job": {"event": "END", "kind": "TAPE", "state": "FAILED"}})
            self.assertNotIn("\033", self.out.getvalue())
        self.out.truncate(0)
        self.out.seek(0)
        Log.setup("", self.out, journal=False)                                  # a StringIO is no terminal
        Log.get("JOB").error("x")
        self.assertNotIn("\033", self.out.getvalue())
        print(".G_COLOR")

    def test_AH_entries(self) -> None:
        "the newest entries are kept as dicts without prefix and colour, numbered; `after` gives only the later ones"
        Log.setup("", self.out, journal=False, color=True)
        Log.get("JOB").debug("hidden")
        Log.get("JOB").info("%s", "job done", extra={"result": "COMPLETED"})
        try:
            raise RuntimeError("broken")
        except RuntimeError:
            Log.get("REST").exception("a\nb")
        first, second = Log.entries()
        self.assertEqual(sorted(first), ["domain", "level", "message", "number", "time"])
        self.assertEqual((first["domain"], first["level"], first["message"]), ("JOB", "INFO", "job done"))
        self.assertRegex(first["time"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}[+-]\d\d:\d\d$")
        self.assertTrue(second["message"].startswith("a\nb\nTraceback"), second["message"])
        self.assertTrue(second["message"].endswith("RuntimeError: broken"), second["message"])
        self.assertEqual(second["number"], first["number"] + 1)
        self.assertEqual(Log.entries(first["number"]), [second])
        self.assertEqual(Log.entries(second["number"]), [])

        with mock.patch.object(Log, "KEPT", 2):
            time.sleep(0.01)                                        # a restart is never this fast
            Log.setup("", self.out, journal=True)
        for text in ("one", "two", "three"):
            Log.get("TOC").info(text)
        self.assertEqual([e["message"] for e in Log.entries()], ["two", "three"])
        self.assertGreater(Log.entries()[0]["number"], second["number"])      # they go on growing after a new start
        print(".H_ENTRIES")

if __name__ == '__main__':
    unittest.main()
