import io
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from typing import Tuple

# Module imports
import logd
from backend.Log import Log

class UT_Logd(unittest.TestCase):

    def setUp(self) -> None:
        self.out = io.StringIO()
        Log.setup("TOC=DEBUG", self.out, journal=True)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), logd.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def post(self, body: str, path: str = "/log") -> Tuple[int, str]:
        host, port = self.server.server_address[:2]
        try:
            with urllib.request.urlopen(urllib.request.Request(f"http://{host}:{port}{path}", body.encode(), method="POST")) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode()

    def test_AA_entry(self) -> None:
        "an entry ends up as a line of its domain, level INFO if none is given"
        self.assertEqual(self.post('{"domain": "TAPE", "level": "error", "message": "nst0: write failed"}')[0], 204)
        self.assertEqual(self.post('{"domain": "REST", "message": "POST /tape/eject"}')[0], 204)
        self.assertEqual(self.out.getvalue(), "<3>TAPE  nst0: write failed\n<6>REST  POST /tape/eject\n")
        print(".A_ENTRY")

    def test_AB_level_of_domain(self) -> None:
        "below the level of its domain it is accepted and dropped"
        self.assertEqual(self.post('{"domain": "JOB", "level": "DEBUG", "message": "hidden"}')[0], 204)
        self.assertEqual(self.post('{"domain": "TOC", "level": "DEBUG", "message": "shown"}')[0], 204)
        self.assertEqual(self.out.getvalue(), "<7>TOC   shown\n")
        print(".B_LEVEL")

    def test_AC_refused(self) -> None:
        "bad entries are 400 with the reason and write nothing; so is a wrong path"
        for body in ('nonsense', '[1]', '{"domain": "DISK", "message": "x"}', '{"domain": "TAPE", "level": "LOUD", "message": "x"}',
                     '{"domain": "TAPE"}', '{"domain": "TAPE", "message": 5}'):
            code, reason = self.post(body)
            self.assertEqual(code, 400, body)
            self.assertTrue(reason, body)
        self.assertEqual(self.post("{}", "/other")[0], 404)
        self.assertEqual(self.out.getvalue(), "")
        print(".C_REFUSED")

    def test_AE_job(self) -> None:
        "the fields of a job step become the same lines as in the program that sent it; a message cannot leave the indent"
        self.assertEqual(self.post('{"domain": "JOB", "message": "WRITE x", "job": {"event": "END", "kind": "TAPE", '
                                   '"state": "FAILED", "elapsed_ms": 500, "exit_code": 1, "stderr": "a\\nb"}}')[0], 204)
        indent: str = "<6>JOB   " + " " * 29
        self.assertEqual(self.out.getvalue().splitlines(), ["<6>JOB   END   TAPE FAILED       0.5s WRITE x",
                                                            indent + "exit code 1", indent + "STDERR: a", indent + "b"])
        self.assertEqual(self.post('{"domain": "JOB", "message": "x", "job": 1}')[0], 400)
        print(".E_JOB")

    def test_AD_injection(self) -> None:
        "a message cannot make a line of its own with a priority of its own"
        self.post('{"domain": "TAPE", "message": "one\\n<0>REST  fake"}')
        self.assertEqual(self.out.getvalue(), "<6>TAPE  one\n<6>TAPE  <0>REST  fake\n")
        print(".D_INJECTION")

if __name__ == '__main__':
    unittest.main()
