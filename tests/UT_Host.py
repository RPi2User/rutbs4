import io
import json
import unittest
from unittest import mock

# Module imports
from backend.Job import Job
from backend.Log import Log
from backend.Version import Version

try:
    from backend.Host import Host
    from backend.Response import Response
except ImportError as ex:       # flask is not installed here
    Host = None
    IMPORT_ERROR: str = str(ex)


@unittest.skipIf(Host is None, "Host needs flask")
class UT_Host(unittest.TestCase):

    def test_AA_version(self) -> None:
        "the answer is a Response with the version as JSON, and the host keeps it"
        host = Host()
        self.assertEqual(host.response.status_code, 0)
        response = host.version()
        self.assertIsInstance(response, Response)
        self.assertEqual((response.status_code, response.mimetype), (200, "application/json"))
        self.assertEqual(json.loads(response.get_data(as_text=True)), Version._asdict())
        self.assertIs(host.response, response)
        print(".A_VERSION")

    def test_AB_asdict(self) -> None:
        "`__str__` is the JSON of `_asdict()`, for the host and its response"
        host = Host()
        host.version()
        self.assertEqual(host.response._asdict(),
                         {"response_body": json.dumps(Version._asdict()), "mimetype": "application/json", "status_code": 200})
        for obj in (host, host.response):
            self.assertEqual(str(obj), json.dumps(obj._asdict(), indent=2))
        print(".B_ASDICT")

    def test_AC_log(self) -> None:
        "the entries as JSON, only those after a number if asked; what is no number is 400"
        Log.setup("", io.StringIO())
        Log.get("JOB").info("one")
        Log.get("TAPE").error("two")
        host = Host()
        response = host.log()
        self.assertEqual((response.status_code, response.mimetype), (200, "application/json"))
        entries = json.loads(response.get_data(as_text=True))
        self.assertEqual([(e["domain"], e["level"], e["message"]) for e in entries], [("JOB", "INFO", "one"), ("TAPE", "ERROR", "two")])
        later = json.loads(host.log(str(entries[0]["number"])).get_data(as_text=True))
        self.assertEqual(later, entries[1:])
        self.assertEqual(host.log("yesterday").status_code, 400)
        self.assertEqual(host.response.status_code, 0)         # the log is not kept
        print(".C_LOG")

    def test_AD_heartbeat_debug(self) -> None:
        "heartbeat is 200 and empty and not kept; debug is 418 unless DEBUG is set"
        host = Host()
        response = host.debug()
        self.assertEqual((response.status_code, response.get_data(as_text=True)), (418, "No Bugs found"))
        beat = host.heartbeat()
        self.assertEqual((beat.status_code, beat.get_data()), (200, b""))
        self.assertIs(host.response, response)
        with mock.patch.object(Host, "DEBUG", True):
            self.assertEqual(host.debug().status_code, 400)
        print(".D_HEARTBEAT_DEBUG")

    def test_AE_threadlimit(self) -> None:
        "1 to the threads of the host, anything else is refused and changes nothing; the change is logged"
        out = io.StringIO()
        Log.setup("", out, journal=True)
        host = Host()
        threads: int = Job.DEFAULT_THREADLIMIT
        with mock.patch.object(Job, "limit", threads):
            response = host.setThreadlimit(1)
            self.assertEqual((response.status_code, response.get_data(as_text=True)), (200, f"ThreadLimit set: 1 of {threads}"))
            self.assertEqual(Job.limit, 1)
            for count in (0, threads + 1):
                self.assertEqual(host.setThreadlimit(count).status_code, 400, count)
            self.assertEqual(Job.limit, 1)
            self.assertEqual(host.setThreadlimit(threads).status_code, 200)     # up again
            self.assertEqual(Job.limit, threads)
        self.assertEqual(out.getvalue(), f"<6>REST  thread limit {threads} -> 1\n<6>REST  thread limit 1 -> {threads}\n")
        print(".E_THREADLIMIT")

if __name__ == '__main__':
    unittest.main()
