import io
import os
import tempfile
import unittest
from unittest import mock

# Module imports
from backend.Job import Job
from backend.Log import Log
from backend.Tape import E_Tape
from backend.TD_Pool import TD_Pool
from backend.Version import Version
from tests.fixtures import FakeTapeDrive

try:
    import tbkd
except ImportError as ex:       # flask or flasgger are not installed here
    tbkd = None
    IMPORT_ERROR: str = str(ex)


@unittest.skipIf(tbkd is None, "tbkd needs flask, flasgger and psutil")
class UT_Tbkd(unittest.TestCase):

    def setUp(self) -> None:
        self.out = io.StringIO()
        Log.setup("REST=DEBUG", self.out, journal=True)
        self.client = tbkd.app.test_client()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp: str = tmp.name
        # never the real drives of the host the tests run on
        fake = tbkd.Host(pool=lambda: TD_Pool(os.path.join(tmp.name, "class"), tmp.name, FakeTapeDrive))
        patch = mock.patch.object(tbkd, "host", fake)
        patch.start()
        self.addCleanup(patch.stop)

    def test_AA_version(self) -> None:
        "the version, and a read is only a DEBUG entry"
        response = self.client.get("/host/version")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), Version._asdict())
        self.assertRegex(self.out.getvalue(), r"^<7>REST  GET -> 200 \(\d+ ms\) +/host/version\n$")
        print(".A_VERSION")

    def test_AB_swagger(self) -> None:
        "Swagger describes these paths and no other"
        spec = self.client.get("/apispec_1.json").get_json()
        drive: list = ["/host/drives/{drive}" + p for p in ("", "/abort", "/benchmark", "/cancel", "/eject", "/format", "/job", "/load",
                                                            "/release", "/reserve", "/restore", "/rewind", "/toc", "/write")]
        self.assertEqual(sorted(spec["paths"]), ["/", "/host", "/host/debug", "/host/drives", *drive, "/host/errors", "/host/errors/{error_id}", "/host/jobs",
                                                 "/host/log", "/host/mounts", "/host/status",
                                                 "/host/threadlimit/{count}", "/host/version"])
        self.assertEqual(spec["info"]["version"], Version.text())
        self.assertEqual(self.client.get("/apidocs/").status_code, 200)
        print(".B_SWAGGER")

    def test_AC_refused(self) -> None:
        "an unknown path is 404, a wrong method 405 and, as it wants to change something, an INFO entry"
        self.assertEqual(self.client.get("/host/nothing").status_code, 404)
        self.assertEqual(self.client.post("/host/version").status_code, 405)
        self.assertRegex(self.out.getvalue(), r"<7>REST  GET -> 404 \(\d+ ms\) +/host/nothing\n")
        self.assertRegex(self.out.getvalue(), r"<6>REST  POST -> 405 \(\d+ ms\) +/host/version\n")
        print(".C_REFUSED")

    def test_AD_error(self) -> None:
        "an exception is a 500, the entry and the traceback are errors of the domain REST"
        with mock.patch.object(Version, "_asdict", side_effect=RuntimeError("broken")):
            self.assertEqual(self.client.get("/host/version").status_code, 500)
        lines = self.out.getvalue().splitlines()
        self.assertTrue(all(line.startswith("<3>REST  ") for line in lines), lines)
        self.assertIn("<3>REST  " + " " * 29 + "RuntimeError: broken", lines)
        self.assertRegex(lines[-1], r"GET -> 500 \(\d+ ms\) +/host/version$")
        print(".D_ERROR")

    def test_AE_log(self) -> None:
        "what was logged can be read, with `after` only what is new"
        self.client.post("/host/version")
        entries = self.client.get("/host/log").get_json()
        self.assertEqual(entries[-1]["domain"], "REST")
        self.assertEqual([entries[-1][key] for key in ("action", "affects", "status")], ["POST", "/host/version", 405])
        newer = self.client.get(f"/host/log?after={entries[-1]['number']}").get_json()
        self.assertEqual([(e["action"], e["affects"], e["status"]) for e in newer], [("GET", "/host/log", 200)])      # the first read, REST=DEBUG
        self.assertEqual(self.client.get("/host/log?after=x").status_code, 400)
        print(".E_LOG")

    def test_AF_paths(self) -> None:
        "every path answers with the status of the Host"
        self.assertEqual(self.client.get("/").get_data(as_text=True), "THIS IS A TBKD BACKEND!")
        self.assertEqual(self.client.get("/host").status_code, 200)
        self.assertEqual(self.client.get("/host/debug").status_code, 418)
        with mock.patch.object(Job, "limit", Job.limit):
            self.assertEqual(self.client.post("/host/threadlimit/1").status_code, 200)
            self.assertEqual(Job.limit, 1)
            self.assertEqual(self.client.post("/host/threadlimit/0").status_code, 400)
            self.assertEqual(self.client.post("/host/threadlimit/-1").status_code, 404)
        self.assertEqual(self.client.get("/host/drives").status_code, 204)
        self.assertEqual(self.client.get("/host/drives/0").get_data(as_text=True), "No such drive: 0")
        for step in ("rewind", "eject", "load", "release", "reserve", "toc", "write", "restore", "format", "benchmark", "cancel", "abort"):
            self.assertEqual(self.client.post(f"/host/drives/0/{step}").status_code, 404)
        self.assertEqual(self.client.get("/host/drives/0/job").status_code, 404)
        self.assertEqual(self.client.get("/host/status").get_json()["tape_drives"], [])
        self.assertIn("mounts", self.client.get("/host/mounts").get_json())
        self.assertIsInstance(self.client.get("/host/jobs").get_json(), list)
        self.assertIsInstance(self.client.get("/host/errors").get_json(), list)
        self.assertEqual(self.client.delete("/host/errors/nothing").status_code, 404)
        self.assertEqual(self.client.delete("/host/errors").status_code, 200)
        print(".F_PATHS")

    def test_AI_drive(self) -> None:
        "the paths of a drive reach the Host with the index of the drive, a body as it was sent"
        os.makedirs(os.path.join(self.tmp, "class", "scsi_tape", "nst0", "device"))
        self.addCleanup(Job.Flush)
        self.assertEqual(self.client.get("/host/drives/0").get_json()["tape_drive"]["environment"]["path"], os.path.join(self.tmp, "nst0"))
        self.assertEqual(self.client.get("/host/drives/nst0").status_code, 404)              # no such path: the index names the drive
        tape = tbkd.host.pool.drives[0]._tape
        tape.state = E_Tape.ONLINE
        self.assertEqual(self.client.post("/host/drives/0/rewind").status_code, 202)
        self.assertEqual(self.client.post("/host/drives/0/eject").get_data(as_text=True), "Eject refused: the drive has orders")
        Job.Flush()
        self.assertEqual(self.client.post("/host/drives/0/load").get_data(as_text=True), "Load refused: a tape is loaded")
        tape.state = E_Tape.UNLOADED
        self.assertEqual(self.client.post("/host/drives/0/load").status_code, 202)
        Job.Flush()
        self.assertEqual(self.client.post("/host/drives/0/release").get_data(as_text=True), "Drive released")
        self.assertEqual(self.client.post("/host/drives/0/reserve").get_data(as_text=True), "Drive reserved")
        self.assertEqual(self.client.get("/host/drives/0/job").status_code, 204)                 # no request yet
        self.assertEqual(self.client.post("/host/drives/0/toc").get_data(as_text=True), "TOC refused: The cartridge in the drive is not loaded")
        tape.state = E_Tape.ONLINE
        self.assertEqual(self.client.post("/host/drives/0/toc").get_data(as_text=True), "TOC queued")
        job = self.client.get("/host/drives/0/job").get_json()
        self.assertEqual((job["request"], job["job"]["state"]), ("toc", "RUNNING"))
        Job.Flush()                                 # the look never ends: the job of the drive stays RUNNING
        self.assertEqual(self.client.post("/host/drives/0/write", data="no JSON").get_data(as_text=True), "Write refused: the body is no JSON object")
        self.assertEqual(self.client.post("/host/drives/0/write", json={}).get_data(as_text=True), "Write refused: no source")
        response = self.client.post("/host/drives/0/write", json={"source": self.tmp, "passphrase": "x"})
        self.assertEqual((response.status_code, response.get_data(as_text=True)), (409, "Write refused: the job of the drive is still running"))
        self.assertEqual(self.client.post("/host/drives/0/restore", data="no JSON").get_data(as_text=True), "Restore refused: the body is no JSON object")
        response = self.client.post("/host/drives/0/restore", json={"target": self.tmp})
        self.assertEqual((response.status_code, response.get_data(as_text=True)), (409, "Restore refused: the job of the drive is still running"))
        response = self.client.post("/host/drives/0/format")
        self.assertEqual((response.status_code, response.get_data(as_text=True)), (409, "Format refused: the job of the drive is still running"))
        self.assertEqual(self.client.post("/host/drives/0/benchmark", data="no JSON").get_data(as_text=True), "Benchmark refused: the body is no JSON object")
        self.assertEqual(self.client.post("/host/drives/0/benchmark", json={"seconds": "60"}).get_data(as_text=True),
                         "Benchmark refused: seconds must be a whole number above 0")
        response = self.client.post("/host/drives/0/benchmark")         # no body: the defaults
        self.assertEqual((response.status_code, response.get_data(as_text=True)), (409, "Benchmark refused: the job of the drive is still running"))
        self.assertEqual(Job.queue, [])
        self.assertEqual(self.client.post("/host/drives/0/cancel").get_data(as_text=True), "Cancel queued")     # it ends the look
        self.assertEqual(self.client.get("/host/drives/0/job").get_json()["job"]["state"], "CANCELLED")
        self.assertEqual(self.client.post("/host/drives/0/abort").get_data(as_text=True), "Abort refused: no job of the drive runs")
        print(".I_DRIVE")

    def test_AG_arguments(self) -> None:
        "--toc-dir is the only argument, the library is /var/lib/tbkd/tocs without it"
        for argv, expected in (([], "/var/lib/tbkd/tocs"), (["--toc-dir", "/mnt/foo/tbkd"], "/mnt/foo/tbkd")):
            with mock.patch("sys.argv", ["tbkd.py"] + argv), mock.patch.object(tbkd, "make_server"), \
                 mock.patch.object(Job, "KillAtExit"), mock.patch.object(Job, "Work"), mock.patch.object(tbkd.host, "start"), \
                 mock.patch.object(tbkd.host, "shutdown"), mock.patch.object(Log, "setup"):
                tbkd.main()
            self.assertEqual(tbkd.host.tocDir, expected, argv)
        with mock.patch("sys.argv", ["tbkd.py", "--port", "1"]), mock.patch("sys.stderr", io.StringIO()):
            with self.assertRaises(SystemExit):
                tbkd.main()
        print(".G_ARGUMENTS")

    def test_AH_stop(self) -> None:
        "however the server ends, also by the SystemExit of a SIGTERM, the host shuts down"
        with mock.patch("sys.argv", ["tbkd.py"]), mock.patch.object(tbkd, "make_server") as server, \
             mock.patch.object(Job, "KillAtExit"), mock.patch.object(Job, "Work"), mock.patch.object(tbkd.host, "start"), \
             mock.patch.object(tbkd.host, "shutdown") as shutdown, mock.patch.object(Log, "setup"):
            server.return_value.serve_forever.side_effect = SystemExit(143)
            with self.assertRaises(SystemExit):
                tbkd.main()
        shutdown.assert_called_once_with()
        print(".H_STOP")

if __name__ == '__main__':
    unittest.main()
