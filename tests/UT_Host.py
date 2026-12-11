import io
import json
import os
import shutil
import tempfile
import threading
import unittest
from time import sleep, time
from unittest import mock

# Module imports
from backend.BlockSizeBenchmark import BlockSizeBenchmark
from backend.CallCommand import CallCommand
from backend.CartridgeMemory import CartridgeMemory
from backend.Command import Command
from backend.FormatJob import FormatJob
from backend.Job import EntryState, Job
from backend.Log import Log, LogEntry
from backend.Mount import Mount
from backend.TableOfContent import TableOfContent
from backend.Tape import E_Tape, Tape
from backend.TD_Pool import TD_Pool
from backend.Version import Version
from backend.WriteJob import WriteJob
from tests.fixtures import FakeTapeDrive, blankToc
from tests.UT_ReadJob import FakeTape

try:
    from backend.Host import Host
    from backend.ReadJob import ReadJob
    from backend.Response import Response
except ImportError as ex:       # flask or psutil are not installed here
    Host = None
    IMPORT_ERROR: str = str(ex)


@unittest.skipIf(Host is None, "Host needs flask and psutil")
class UT_Host(unittest.TestCase):

    """
    No test here touches a real drive: the host gets a pool over a fake sysfs (`self.sysfs`, empty unless `_plug()`).
    """

    def setUp(self) -> None:
        Job.Flush()
        Job.Forget()
        self.addCleanup(Job.Forget)
        self.addCleanup(Job.Flush)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp: str = tmp.name
        self.sysfs: str = os.path.join(self.tmp, "class")

    def _host(self, **args) -> "Host":
        return Host(pool=lambda: TD_Pool(self.sysfs, self.tmp, FakeTapeDrive), tocDir=os.path.join(self.tmp, "lib", "tocs"), **args)

    def _plug(self, nst: str, wwid: str = "") -> None:
        device: str = os.path.join(self.sysfs, "scsi_tape", nst, "device")
        os.makedirs(device)
        if wwid:
            with open(os.path.join(device, "wwid"), "w") as f:
                f.write(wwid + "\n")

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
        host = self._host()
        host.version()
        self.assertEqual(host.response._asdict(),
                         {"response_body": json.dumps(Version._asdict()), "mimetype": "application/json", "status_code": 200})
        self.assertEqual(str(host.response), json.dumps(host.response._asdict(), indent=2))
        data: dict = host._asdict()         # the load changes from call to call: the same one for both
        with mock.patch.object(Host, "_asdict", return_value=data):
            self.assertEqual(str(host), json.dumps(data, indent=2))
        print(".B_ASDICT")

    def test_AC_log(self) -> None:
        "the entries as JSON, only those after a number if asked; what is no number is 400"
        Log.setup("", io.StringIO())
        Log.get("JOB").info(LogEntry("one"))
        Log.get("TAPE").error(LogEntry("two"))
        host = Host()
        response = host.log()
        self.assertEqual((response.status_code, response.mimetype), (200, "application/json"))
        entries = json.loads(response.get_data(as_text=True))
        self.assertEqual([(e["domain"], e["level"], e["action"]) for e in entries], [("JOB", "INFO", "one"), ("TAPE", "ERROR", "two")])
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

    def test_AJ_greeter(self) -> None:
        "the greeting is text, and it is kept"
        host = Host()
        response = host.greeter()
        self.assertEqual((response.status_code, response.mimetype, response.get_data(as_text=True)),
                         (200, "text/plain", "THIS IS A TBKD BACKEND!"))
        self.assertIs(host.response, response)
        print(".J_GREETER")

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
        self.assertEqual(out.getvalue(), "".join("<6>REST  " + change.ljust(29) + "thread limit\n"
                                                 for change in (f"{threads} -> 1", f"1 -> {threads}")))
        print(".E_THREADLIMIT")

    def test_AF_status(self) -> None:
        "the host with its load; the status holds the last answer and is not kept itself, so it does not grow"
        machine_id: str = os.path.join(self.tmp, "machine-id")
        with open(machine_id, "w") as f:
            f.write("0123456789abcdef\n")
        host = self._host(machine_id=machine_id)
        kept = host.version()
        first = host.status()
        self.assertEqual((first.status_code, first.mimetype), (200, "application/json"))
        data = json.loads(first.get_data(as_text=True))
        self.assertEqual(sorted(data), sorted(["timestamp", "hostname", "host_uuid", "ip_addr", "uptime", "cpu_by_core",
                                               "thread_count", "thread_limit", "mem", "load", "tape_drives", "mounts", "jobs",
                                               "errors", "last_response"]))
        self.assertEqual(data["host_uuid"], "0123456789abcdef")
        self.assertEqual((len(data["cpu_by_core"]), len(data["load"])), (os.cpu_count(), 3))
        self.assertEqual((data["thread_limit"], data["tape_drives"]), (Job.limit, []))
        self.assertGreater(data["mem"]["total"], 0)
        self.assertEqual(data["last_response"], kept._asdict())
        self.assertIs(host.response, kept)
        self.assertEqual(json.loads(host.status().get_data(as_text=True))["last_response"], kept._asdict())
        print(".F_STATUS")

    def test_AG_no_fingerprint(self) -> None:
        "without the machine id file the host has no fingerprint and says so in the log"
        out = io.StringIO()
        Log.setup("", out, journal=True)
        self.assertEqual(self._host(machine_id=os.path.join(self.tmp, "missing")).uuid, "")
        self.assertIn("<4>REST  READ FAILED", out.getvalue())
        print(".G_NO_FINGERPRINT")

    def test_AH_drives(self) -> None:
        "204 without a drive; a drive that comes later is found at the next heartbeat, reserved, and stays the same one"
        host = self._host()
        self.assertEqual(host.drives().status_code, 204)
        self._plug("nst0")
        self.assertEqual(host.drives().status_code, 204)        # nobody looked yet
        with mock.patch.object(FakeTapeDrive, "_reservation", return_value=True) as reservation:
            host.beat()
        self.assertEqual([c.args[0].__name__ for c in reservation.call_args_list], ["reserve"])
        response = host.drives()
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.get_data(as_text=True))
        self.assertEqual(sorted(data), ["messages", "tape_drives", "timestamp"])
        self.assertEqual([d["environment"]["path"] for d in data["tape_drives"]], [os.path.join(self.tmp, "nst0")])
        self.assertTrue(any("no wwid" in m for m in data["messages"]))
        drive = host.pool.drives[0]
        self._plug("nst1")
        host.beat()
        self.assertEqual(len(json.loads(host.status().get_data(as_text=True))["tape_drives"]), 2)
        self.assertIs(host.pool.drives[0], drive)
        print(".H_DRIVES")

    def test_AI_mounts(self) -> None:
        "the mounts of `findmnt` without the file systems that live in memory"
        found = [Mount("/dev/sda1", "ext4", 100, 40, "/", 60), Mount("tmpfs", "tmpfs", 10, 0, "/run", 10),
                 Mount("udev", "devtmpfs", 10, 0, "/dev", 10), Mount("efivarfs", "efivarfs", 1, 0, "/sys/firmware/efi/efivars", 1)]
        with mock.patch.object(Mount, "list", return_value=found):
            data = json.loads(self._host().mounts().get_data(as_text=True))
        self.assertEqual(sorted(data), ["mounts", "timestamp"])
        self.assertEqual(data["mounts"], [found[0]._asdict()])
        print(".I_MOUNTS")

    def test_AK_driveTrouble(self) -> None:
        "a search that fails or a drive that cannot be set up or described never takes an answer away; it is logged once"
        out = io.StringIO()
        Log.setup("", out, journal=True)

        def broken() -> TD_Pool:
            raise OSError("no sysfs today")

        host = Host(pool=broken)
        host.beat()
        host.beat()
        data = json.loads(host.drives().get_data(as_text=True))
        self.assertEqual((data["tape_drives"], data["messages"]), ([], ["[ERROR] the search for drives failed, OSError: no sysfs today"]))
        self.assertEqual(host.status().status_code, 200)
        self.assertEqual(out.getvalue().count("TAPE  SEARCH FAILED"), 1)

        self._plug("nst0")
        host = self._host()
        with mock.patch.object(FakeTapeDrive, "_asdict", side_effect=RuntimeError("mute")), \
             mock.patch.object(FakeTapeDrive, "poll", side_effect=RuntimeError("deaf")):
            described = json.loads(host.status().get_data(as_text=True))["tape_drives"]
        self.assertEqual(described, [{"environment": {"path": os.path.join(self.tmp, "nst0")}, "error": "RuntimeError: mute"}])
        print(".K_DRIVE_TROUBLE")

    def test_AL_snapshot(self) -> None:
        "status, drives and mounts answer with what the last heartbeat saw; a beat removes what the one before asked"
        host = self._host()
        self._plug("nst0")
        seen = host.beat()
        for _ in range(2):
            self.assertEqual(json.loads(host.status().get_data(as_text=True))["timestamp"], seen["timestamp"])
            self.assertEqual(json.loads(host.mounts().get_data(as_text=True)), {"timestamp": seen["timestamp"], "mounts": seen["mounts"]})
        asked = Job.Run(Command("true"))
        self.assertIn(asked, [e.command for e in Job.urgent])
        sleep(0.01)
        self.assertGreater(host.beat()["timestamp"], seen["timestamp"])
        self.assertNotIn(asked, [e.command for e in Job.urgent])
        self.assertEqual([j["caller"] for j in host.snapshot["jobs"]], [Job.PollCaller()])     # `findmnt` of this beat
        print(".L_SNAPSHOT")

    def test_AM_beats(self) -> None:
        "the heartbeat runs by itself, one that fails does not end it, stop() does"
        host = self._host()
        beats: list = []

        def beat() -> None:
            beats.append(time())
            if len(beats) == 1:
                raise RuntimeError("the first one fails")

        out = io.StringIO()
        Log.setup("", out, journal=True)
        with mock.patch.object(host, "beat", side_effect=beat):
            host.start(interval=0.02)
            end = time() + 5
            while len(beats) < 3 and time() < end:
                sleep(0.01)
            host.stop()
            count = len(beats)
            sleep(0.1)
        self.assertGreaterEqual(count, 3)
        self.assertEqual(len(beats), count)
        self.assertIn("<3>REST  HEARTBEAT FAILED", out.getvalue())
        print(".M_BEATS")

    def test_AN_jobs_and_errors(self) -> None:
        "the registry by caller and the error archive; an error is deleted by its id, or all of them"
        Log.setup("", io.StringIO())
        host = self._host()
        for caller, command in (("tape-A", "false"), ("tape-B", "sh -c 'exit 3'"), ("tape-C", "true")):
            Job.Wait([Job.Add(Command(command), runlist=Job.NewList(caller), action="step")], 10)
        Job.Refresh()
        jobs = {j["caller"]: j for j in json.loads(host.jobs().get_data(as_text=True))}
        self.assertEqual([jobs[c]["state"] for c in ("tape-A", "tape-B", "tape-C")], ["FAILED", "FAILED", "COMPLETED"])
        errors = json.loads(host.errors().get_data(as_text=True))
        self.assertEqual([(e["caller"], e["count"]) for e in errors], [("tape-A", 1), ("tape-B", 1)])
        self.assertEqual(host.response.status_code, 0)          # neither is kept
        self.assertEqual(host.deleteError(errors[0]["id"]).status_code, 200)
        self.assertEqual(host.deleteError(errors[0]["id"]).status_code, 404)
        response = host.deleteErrors()
        self.assertEqual((response.status_code, response.get_data(as_text=True)), (200, "1 errors deleted"))
        self.assertEqual(json.loads(host.errors().get_data(as_text=True)), [])
        print(".N_JOBS_ERRORS")

    def test_AO_library(self) -> None:
        "the start makes the TOC library; if that is impossible the host runs anyway and says so"
        self.assertEqual(Host.TOC_DIR, "/var/lib/tbkd/tocs")
        out = io.StringIO()
        Log.setup("", out, journal=True)
        host = self._host()
        with mock.patch.object(host, "beat"):
            host.start()
            host.stop()
            self.assertTrue(os.path.isdir(os.path.join(self.tmp, "lib", "tocs")))
            host.tocDir = os.path.join(self.tmp, "nst-file")
            open(host.tocDir, "w").close()
            host.start()
            host.stop()
        self.assertIn("<3>TOC   OPEN FAILED", out.getvalue())
        print(".O_LIBRARY")

    def test_AP_shutdown(self) -> None:
        "the end: what cannot be killed is waited for, the rest is stopped, nothing new starts, then every drive is released"
        out = io.StringIO()
        Log.setup("", out, journal=True)
        host = self._host()
        self._plug("nst0")
        self._plug("nst1")
        host.beat()
        events: list = []

        def eject() -> None:
            sleep(0.4)
            events.append("eject done")

        call = Job.Add(CallCommand(eject), tape="a", action="EJECT")
        process = Job.Add(Command("sleep 30"), tape="b", action="WRITE")
        later: list = []
        Job.Add(Command("true"), dependsOn=call, then=lambda: later.append("started"))
        Job.Work(20)
        while Job.Get(process).state is not EntryState.RUNNING or Job.Get(call).state is not EntryState.RUNNING:
            sleep(0.01)
        command = Job.Get(process).command

        def released(drive, operation) -> bool:
            command.status()
            events.append((operation.__name__, os.path.basename(drive.path), command.running, len(Job.queue)))
            return True

        began = time()
        stopped: list = []
        real = host.stop
        host.stop = lambda: stopped.append(Job.scheduler) or real()        # the scheduler is gone before anything else
        with mock.patch.object(FakeTapeDrive, "_reservation", autospec=True, side_effect=released):
            host.shutdown()
        self.assertLess(time() - began, 10)             # the process was not waited for
        self.assertEqual(events, ["eject done", ("release", "nst0", False, 0), ("release", "nst1", False, 0)])
        self.assertEqual((later, Job.scheduler, stopped), ([], None, [None]))
        self.assertIn("<6>TAPE  WAIT ", out.getvalue())
        print(".P_SHUTDOWN")

    def test_AQ_shutdownGivesUp(self) -> None:
        "a call that never returns does not hold the stop; a drive that cannot be released is in the log, the others are released"
        out = io.StringIO()
        Log.setup("", out, journal=True)
        host = self._host()
        self._plug("nst0")
        self._plug("nst1")
        host.beat()
        stuck = threading.Event()
        call = Job.Add(CallCommand(stuck.wait), tape="a", action="REWIND")
        Job.Refresh()
        self.addCleanup(stuck.set)
        asked: list = []

        def release(drive) -> bool:
            asked.append(os.path.basename(drive.path))
            if len(asked) == 1:
                raise OSError("busy")
            return True

        with mock.patch.object(Host, "STOP_WAIT", 0.2), mock.patch.object(FakeTapeDrive, "release", autospec=True, side_effect=release):
            host.shutdown()
        self.assertEqual(asked, ["nst0", "nst1"])
        self.assertIn("<3>TAPE  RELEASE FAILED ", out.getvalue())
        self.assertIn("<3>TAPE  " + " " * 29 + "OSError: busy\n", out.getvalue())
        print(".Q_SHUTDOWN_GIVES_UP")

    def test_AR_releaseABusyDrive(self) -> None:
        "a drive that is still busy is asked again until it is free; another refusal is taken as it is, and the waiting ends"
        Log.setup("", io.StringIO())
        host = self._host()
        self._plug("nst0")
        host.beat()
        for answers, stop_wait, expected in (([("EBUSY", False), ("EBUSY", False), ("", True)], 5, 3),
                                             ([("release /dev/nst0: Reservation conflict", False), ("", True)], 5, 1),
                                             ([("EBUSY", False)] * 100, 0.1, None)):
            tries: list = []

            def release(drive) -> bool:
                drive.error, done = answers[len(tries)]
                tries.append(done)
                return done

            began = time()
            with mock.patch.object(Host, "STOP_WAIT", stop_wait), mock.patch.object(Host, "BUSY_RETRY", 0.02), \
                 mock.patch.object(FakeTapeDrive, "release", autospec=True, side_effect=release):
                host.shutdown()
            self.assertLess(time() - began, 3)
            if expected:
                self.assertEqual(len(tries), expected)
            else:
                self.assertGreater(len(tries), 1)
        print(".R_RELEASE_BUSY")

    def test_AS_oneDrive(self) -> None:
        "a drive is named by its index and described as it is now; it keeps the index, a gone one is 404 and null"
        Log.setup("", io.StringIO())
        host = self._host()
        self._plug("nst0", "naa.5005")
        self._plug("nst1", "naa.5005")
        self._plug("nst2")
        for index, path in ((0, "nst0"), (1, "nst2")):
            response = host.drive(index)        # the first request is the first heartbeat
            self.assertEqual(response.status_code, 200, index)
            data = json.loads(response.get_data(as_text=True))
            self.assertEqual(sorted(data), ["tape_drive", "timestamp"])
            self.assertEqual(data["tape_drive"]["environment"]["path"], os.path.join(self.tmp, path), index)
        host.pool.drives[0].Rewind()
        self.assertEqual(json.loads(host.drive(0).get_data(as_text=True))["tape_drive"]["state"], "QUEUED")
        self.assertEqual(json.loads(host.drives().get_data(as_text=True))["tape_drives"][0]["state"], "IDLE")   # the heartbeat saw it before
        Job.Flush()
        for index in (2, -1):
            response = host.drive(index)
            self.assertEqual((response.status_code, response.get_data(as_text=True)), (404, "No such drive: " + str(index)))

        for name in ("nst0", "nst1"):           # drive 0 is gone: drive 1 keeps its index
            shutil.rmtree(os.path.join(self.sysfs, "scsi_tape", name))
        host.beat()
        self.assertEqual(host.drive(0).status_code, 404)
        self.assertEqual(json.loads(host.drive(1).get_data(as_text=True))["tape_drive"]["environment"]["path"], os.path.join(self.tmp, "nst2"))
        drives = json.loads(host.drives().get_data(as_text=True))["tape_drives"]
        self.assertEqual((drives[0], drives[1]["environment"]["path"]), (None, os.path.join(self.tmp, "nst2")))
        print(".S_ONE_DRIVE")

    def test_AT_steps(self) -> None:
        "rewind, eject and load each have their own rule on the tape, asked right before; queued and answered at once"
        Log.setup("", io.StringIO())
        host = self._host()
        self._plug("nst0", "naa.5005")
        host.drive(0)
        drive = host.pool.drives[0]
        allowed: dict = {"rewind": {E_Tape.ONLINE, E_Tape.WRITE_PROTECT, E_Tape.UNKNOWN},
                         "eject": {E_Tape.ONLINE, E_Tape.WRITE_PROTECT, E_Tape.UNKNOWN},
                         "load": {E_Tape.UNLOADED, E_Tape.UNKNOWN}}
        for step, states in allowed.items():
            for state in E_Tape:
                drive._tape.state = state
                response = getattr(host, step)(0)
                self.assertIs(host.response, response)
                if state not in states:
                    self.assertEqual(response.status_code, 409, (step, state))
                    self.assertTrue(response.get_data(as_text=True).startswith(step.capitalize() + " refused: "))
                    self.assertEqual(Job.queue, [])
                    continue
                self.assertEqual((response.status_code, response.get_data(as_text=True)), (202, step.capitalize() + " queued"))
                self.assertEqual([(e.action, e.tape) for e in Job.queue], [(step.upper(), "naa.5005")])
                Job.Flush()
        drive._tape.state = E_Tape.ONLINE
        self.assertEqual(host.load(0).get_data(as_text=True), "Load refused: a tape is loaded")
        drive._tape.state = E_Tape.UNLOADED         # the LTO-3 answers a second eject with EIO and stays ERROR
        self.assertEqual(host.eject(0).get_data(as_text=True), "Eject refused: the cartridge is unloaded already")
        self.assertEqual(host.rewind(1).status_code, 404)

        def unloaded(reread: bool) -> None:
            drive._tape.state = E_Tape.UNLOADED
        with mock.patch.object(drive, "refreshTape", side_effect=unloaded) as asked:
            self.assertEqual(host.load(0).status_code, 202)         # the drive says unloaded, the heartbeat saw a tape
        asked.assert_called_once_with(reread=False)
        with mock.patch.object(drive, "refreshTape") as asked:
            refused = host.eject(0)
        self.assertEqual((refused.status_code, refused.get_data(as_text=True)), (409, "Eject refused: the drive has orders"))
        asked.assert_not_called()                                   # a question between two steps makes the next fail
        self.assertEqual(len(Job.queue), 1)
        print(".T_STEPS")

    def test_AU_reservation(self) -> None:
        """
        release gives the drive back and reserve takes it again; a refusal says why; nothing while the drive has orders.
        A released drive takes nothing but reserve, and the heartbeat does not ask it
        """
        Log.setup("", io.StringIO())
        host = self._host()
        self._plug("nst0")
        response = host.reservation(0, reserve=False)
        self.assertEqual((response.status_code, response.get_data(as_text=True)), (200, "Drive released"))
        drive = host.pool.drives[0]
        self.assertTrue(drive._released)            # the heartbeat does not take it again
        said = lambda response: (response.status_code, response.get_data(as_text=True))
        why: str = " refused: the drive is released: reserve takes it back"
        with mock.patch.object(drive, "_ask") as asked:
            for name, step in (("Rewind", host.rewind), ("Eject", host.eject), ("Load", host.load), ("TOC", host.toc),
                               ("Format", host.format)):
                self.assertEqual(said(step(0)), (409, name + why))
            self.assertEqual(said(host.benchmark(0, {})), (409, "Benchmark" + why))
            self.assertEqual(said(host.write(0, {"source": self.tmp})), (409, "Write" + why))
            self.assertEqual(said(host.restore(0, {"target": self.tmp})), (409, "Restore" + why))
            host.beat()
            asked.assert_not_called()               # the operator may run dd by hand meanwhile
        self.assertEqual(Job.queue, [])
        self.assertEqual(host.reservation(0, reserve=True).get_data(as_text=True), "Drive reserved")
        self.assertFalse(drive._released)

        def refuse(operation) -> bool:
            drive.error = operation.__name__ + " /dev/nst0: Reservation conflict"
            return False

        with mock.patch.object(drive, "_reservation", side_effect=refuse):
            response = host.reservation(0, reserve=True)
        self.assertEqual((response.status_code, response.get_data(as_text=True)),
                         (409, "Reserve refused: reserve /dev/nst0: Reservation conflict"))
        drive.Rewind()
        with mock.patch.object(drive, "_reservation") as asked:
            response = host.reservation(0, reserve=False)
        self.assertEqual((response.status_code, response.get_data(as_text=True)), (409, "Release refused: the drive has orders"))
        asked.assert_not_called()
        self.assertEqual(host.reservation(1, reserve=False).status_code, 404)
        print(".U_RESERVATION")

    def test_AV_end(self) -> None:
        """
        cancel and abort end the last request of the drive, else the heartbeat's look, and answer at once; 409 without
        a job that runs, 404 for an unknown drive. A write after a look that was ended is told to read it again.
        """
        Log.setup("", io.StringIO())
        host = self._host()
        self._plug("nst0", "naa.5005")
        said = lambda response: (response.status_code, response.get_data(as_text=True))
        self.assertEqual(host.end(1, abort=False).status_code, 404)
        self.assertEqual(said(host.end(0, abort=False)), (409, "Cancel refused: no job of the drive runs"))
        host.beat()
        drive = host.pool.drives[0]
        drive._tape.state = E_Tape.ONLINE
        drive.rewindCommand = Command("sleep 30")       # a look that does not end by itself
        host.beat()
        look = host.looks[drive.id]
        Job.Refresh()
        response = host.end(0, abort=True)              # the heartbeat's look: no request of a client
        self.assertEqual(said(response), (202, "Abort queued"))
        self.assertIs(host.response, response)
        self.assertTrue(Job.Wait([e.id for e in look._look], 10))
        self.assertEqual((look.state, host.job(0).status_code), ("ABORTED", 204))
        self.assertEqual(said(host.write(0, {"source": self.tmp})), (409, "Write refused: the look at the leading TOC was aborted: toc reads it again"))

        self.assertEqual(host.toc(0).status_code, 202)
        toc = host.requests[drive.id][1]
        toc._look[2].command.cmd = "true"               # its closing rewind ends
        Job.Refresh()
        self.assertEqual(said(host.end(0, abort=False)), (202, "Cancel queued"))
        self.assertTrue(Job.Wait([e.id for e in toc._look], 10))
        data = json.loads(host.job(0).get_data(as_text=True))
        self.assertEqual((data["request"], data["job"]["state"]), ("toc", "CANCELLED"))
        self.assertEqual(said(host.end(0, abort=True)), (409, "Abort refused: no job of the drive runs"))
        self.assertEqual([e for e in Job.queue if e.state not in Job.FINISHED], [])
        self.assertEqual(Job.Run(Command("pgrep -x -f 'sleep 30'")).stdout, [])
        print(".V_END")

    def test_AW_takenOver(self) -> None:
        "a step that finished between two beats is taken over by its drive, also after the registry forgot it"
        out = io.StringIO()
        Log.setup("", out, journal=True)
        host = self._host()
        self._plug("nst0")
        host.beat()
        drive = host.pool.drives[0]
        drive._tape.state = E_Tape.ONLINE
        drive.ejectCommand = Command("true")
        self.assertEqual(host.eject(0).status_code, 202)
        self.assertTrue(Job.Wait([drive.entries[-1][1].id], 10))   # nobody looks at the drive meanwhile
        Job.Recycle(Job.PollCaller())                               # forgotten before the beat: its order does not matter
        self.assertEqual(Job.queue, [])
        host.beat()
        self.assertEqual(drive.tape.state, E_Tape.UNLOADED)         # the drive took it over all the same
        self.assertIn("<6>TAPE  EJECT COMPLETED", out.getvalue())
        print(".W_TAKEN_OVER")

    def test_AX_toc(self) -> None:
        """
        toc is refused without a usable tape, while the drive has orders or its job runs, not for another job of the host;
        else queued and answered at once. job says how it went, from what the job kept.
        """
        Log.setup("", io.StringIO())
        host = self._host()
        self._plug("nst0", "naa.5005")
        self.assertEqual((host.job(0).status_code, host.response.status_code), (204, 0))     # no request since the start, not kept
        self.assertEqual((host.job(1).status_code, host.toc(1).status_code), (404, 404))
        drive = host.pool.drives[0]
        drive.rewindCommand = Command("true")
        with open(drive.path, "w") as f:            # the device is a file: a formatted tape
            f.write(blankToc(drive, "tape-1"))

        drive._tape.state = E_Tape.NO_TAPE
        refused = host.toc(0)
        self.assertEqual((refused.status_code, refused.get_data(as_text=True)), (409, "TOC refused: no tape in the drive"))
        self.assertIs(host.response, refused)
        self.assertEqual((Job.queue, host.job(0).status_code), ([], 204))

        drive._tape.state = E_Tape.ONLINE
        response = host.toc(0)
        self.assertEqual((response.status_code, response.get_data(as_text=True)), (202, "TOC queued"))
        self.assertIs(host.response, response)
        self.assertEqual([(e.action, e.caller, e.drive) for e in Job.queue],
                         [(a, Job.DriveCaller("naa.5005"), "naa.5005") for a in ("REWIND", "READ", "REWIND", "CHECK")])      # a job of the drive
        data = json.loads(host.job(0).get_data(as_text=True))
        self.assertEqual(sorted(data), ["job", "request", "timestamp"])
        self.assertEqual((data["request"], data["job"]["state"], data["job"]["header"]), ("toc", "RUNNING", {}))
        self.assertEqual(data["job"]["runlist"], Job.queue[0].runlist)                     # its entries in /host/jobs
        self.assertEqual(host.toc(0).get_data(as_text=True), "TOC refused: the drive has orders")

        self.assertTrue(Job.Wait([e.id for e in Job.queue], 10))
        job = json.loads(host.job(0).get_data(as_text=True))["job"]
        self.assertEqual((job["state"], job["header"]["fingerprint"], job["header"]["state"], job["messages"], job["files"]),
                         ("OPEN", "tape-1", "BLANK", [], []))
        Job.NewList(Job.DriveCaller(drive.id))      # the next look of the drive: the registry forgets this one
        self.assertEqual(Job.queue, [])
        self.assertEqual(json.loads(host.job(0).get_data(as_text=True))["job"], job)

        with open(drive.path, "w") as f:
            f.write("no TOC")
        self.assertEqual(host.toc(0).status_code, 202)
        self.assertTrue(Job.Wait([e.id for e in Job.queue], 10))
        job = json.loads(host.job(0).get_data(as_text=True))["job"]
        self.assertEqual((job["state"], job["header"], job["messages"]),
                         ("FAILED", {}, ["Cannot read the first TOC: the first tape file is not a tbkd TOC"]))
        self.assertEqual(Job.Errors(), [])          # the tape needs a format, no step failed

        Job.Add(Command("true"), runlist=Job.NewList(Job.host))     # a job of the host: no reason
        self.assertEqual(host.toc(0).get_data(as_text=True), "TOC queued")
        Job.Flush()
        with mock.patch.object(ReadJob, "state", new_callable=mock.PropertyMock, return_value="RUNNING"):
            self.assertEqual(host.toc(0).get_data(as_text=True), "TOC refused: the job of the drive is still running")
        self.assertEqual(Job.queue, [])
        print(".X_TOC")

    def test_AY_ordersAreTheState(self) -> None:
        "a chip read gives the drive orders: one drive says so in its state, not IDLE while a step is refused for them"
        Log.setup("", io.StringIO())
        host = self._host()
        self._plug("nst0", "naa.5005")
        host.drive(0)
        drive = host.pool.drives[0]
        drive._tape.state = E_Tape.ONLINE
        CartridgeMemory(drive.path, drive.id).read()            # as the drive queues it when it finds a tape
        self.assertEqual(json.loads(host.drive(0).get_data(as_text=True))["tape_drive"]["state"], "QUEUED")
        self.assertEqual(host.rewind(0).get_data(as_text=True), "Rewind refused: the drive has orders")
        print(".Y_ORDERS_ARE_THE_STATE")

    def test_AZ_write(self) -> None:
        """
        write continues the look of toc: refused without one, after a failed one, for another tape, a wrong body, a
        source that cannot be written; else queued and answered at once with the fingerprint the look found. A tape
        swapped since the look is not written.
        Unencrypted unless a passphrase is given, then AES256CBC unless named; SHA256 unless named.
        """
        Log.setup("", io.StringIO())
        host = self._host()
        self._plug("nst0", "naa.5005")
        source: str = os.path.join(self.tmp, "in")
        os.makedirs(source)
        with open(os.path.join(source, "a.bin"), "wb") as f:
            f.write(os.urandom(5000))
        body: dict = {"source": source, "passphrase": "secret"}
        host.drive(0)
        drive = host.pool.drives[0]
        drive.rewindCommand = Command("true")
        drive._tape.state = E_Tape.ONLINE
        with open(drive.path, "w") as f:            # the device is a file: a formatted tape
            f.write(blankToc(drive, "tape-1"))

        said = lambda response: (response.status_code, response.get_data(as_text=True))
        self.assertEqual(host.write(1, body).status_code, 404)
        for wrong, why in ((None, "the body is no JSON object"), ({}, "no source"), ({"source": source, "eject": "yes"}, "eject must be true or false"),
                           ({"source": source, "passphrase": 7}, "passphrase must be a string"),
                           ({"source": source, "encryption": "ROT13"}, "encryption must be one of NONE, AES128CBC, AES256CBC, AES128CTR, AES256CTR"),
                           ({"source": source, "checksum": 5}, "checksum must be one of MD5, SHA256, SHA512, NONE"),
                           ({"source": source, "encryption": "aes256cbc"}, "encryption AES256CBC needs a passphrase"),
                           ({"source": source, "passphrase": "x", "encryption": "none"}, "encryption NONE takes no passphrase"),
                           ({"source": source, "pasphrase": "x"}, "unknown field pasphrase"),    # else the tape is written plain
                           ({"sourc": source, "target": source}, "unknown fields sourc, target")):
            self.assertEqual(said(host.write(0, wrong)), (400, "Write refused: " + why))
        self.assertEqual(said(host.write(0, body)), (409, "Write refused: the leading TOC of this tape is not read yet: the heartbeat reads it, or toc"))

        self.assertEqual(host.toc(0).status_code, 202)
        self.assertTrue(Job.Wait([e.id for e in Job.queue], 10))
        look = host.requests[drive.id][1]
        looked: list = list(Job.queue)
        self.assertTrue(said(host.write(0, {"source": os.path.join(self.tmp, "none"), "passphrase": "x"}))[1].startswith("Write refused: scanning"))
        drive._tape = Tape()                        # the drive found another tape since
        drive._tape.state = E_Tape.ONLINE
        self.assertEqual(said(host.write(0, body)), (409, "Write refused: the leading TOC of this tape is not read yet: the heartbeat reads it, or toc"))
        drive._tape = look.tape
        self.assertEqual(Job.queue, looked)         # nothing of all that was queued

        response = host.write(0, body)
        self.assertEqual(said(response), (202, "Write queued"))
        self.assertIs(host.response, response)
        self.assertEqual({e.caller for e in Job.queue if e not in looked}, {"tape-1"})     # the job of the tape, the fingerprint from the look
        data = json.loads(host.job(0).get_data(as_text=True))
        self.assertEqual((data["request"], data["job"]["state"], data["job"]["source"], data["job"]["fingerprint"]),
                         ("write", "RUNNING", source, "tape-1"))
        self.assertEqual((data["job"]["encryption"], data["job"]["checksum"]), ("AES256CBC", "SHA256"))     # a passphrase alone
        self.assertEqual(host.toc(0).get_data(as_text=True), "TOC refused: the drive has orders")
        self.assertTrue(host.requests[drive.id][1].wait(30))
        job = json.loads(host.job(0).get_data(as_text=True))["job"]
        self.assertEqual((job["state"], [f["state"] for f in job["files"]]), ("COMPLETED", ["IDLE"]))
        with open(drive.path) as f:                 # the trailing TOC is what is left on the fake tape
            self.assertEqual(TableOfContent.readHeader(f.read())["fingerprint"], "tape-1")
        self.assertEqual(said(host.write(0, body)), (409, "Write refused: the leading TOC of this tape is not read yet: the heartbeat reads it, or toc"))

        with open(drive.path, "w") as f:
            f.write(blankToc(drive, "tape-1"))
        self.assertEqual(host.toc(0).status_code, 202)
        self.assertTrue(Job.Wait([e.id for e in Job.queue if e.caller == Job.DriveCaller(drive.id)], 10))
        Job.Add(Command("true"), runlist=Job.NewList("tape-1"))         # the same tape in another drive, its job not started
        self.assertEqual(said(host.write(0, body)), (409, "Write refused: a job of the tape runs"))
        Job.Flush()                                 # the look had ended: the write still continues it

        self.assertEqual(said(host.write(0, {"source": source, "passphrase": None, "checksum": "none"})), (202, "Write queued"))
        plain = host.requests[drive.id][1]
        self.assertEqual((plain._asdict()["encryption"], plain._asdict()["checksum"]), ("NONE", "NONE"))     # no passphrase: unencrypted
        self.assertTrue(plain.wait(30))
        self.assertEqual(plain.state, "COMPLETED")
        with open(drive.path) as f:
            self.assertEqual(TableOfContent.open(f.read())["header"]["body_cipher"], "NONE")                # opens without a passphrase

        with open(drive.path, "w") as f:
            f.write("no TOC")
        self.assertEqual(host.toc(0).status_code, 202)
        self.assertTrue(Job.Wait([e.id for e in Job.queue], 10))
        self.assertEqual(said(host.write(0, body)), (409, "Write refused: cannot read the first TOC: the first tape file is not a tbkd TOC. "
                                                          "Change the tape, or format it (this destroys what is on it)"))

        with open(drive.path, "w") as f:
            f.write(blankToc(drive, "tape-2"))
        self.assertEqual(host.toc(0).status_code, 202)
        self.assertTrue(Job.Wait([e.id for e in Job.queue], 10))
        with open(drive.path, "w") as f:            # swapped between the look and the write, the drive did not see it
            f.write(blankToc(drive, "tape-3"))
        self.assertEqual(said(host.write(0, body)), (202, "Write queued"))
        swapped = host.requests[drive.id][1]
        self.assertTrue(swapped.wait(30))
        self.assertEqual(swapped.state, "REFUSED")
        self.assertRegex(swapped._asdict()["messages"][0], r"^The tape in the drive is not the one the look read \(its leading TOC is tape-3 ")
        with open(drive.path) as f:
            self.assertEqual(TableOfContent.readHeader(f.read())["fingerprint"], "tape-3")     # nothing written
        print(".Z_WRITE")

    def test_BA_heartbeatLooks(self) -> None:
        """
        the heartbeat reads the TOC of a tape it has not looked at, once, however it went: not for a released drive, not
        while the drive has orders. A write continues that look without toc, and the heartbeat looks again after it.
        """
        Log.setup("", io.StringIO())
        host = self._host()
        self._plug("nst0", "naa.5005")
        host.beat()
        drive = host.pool.drives[0]
        drive.rewindCommand = Command("true")
        with open(drive.path, "w") as f:            # the device is a file: a formatted tape
            f.write(blankToc(drive, "tape-1"))
        self.assertEqual((Job.queue, host.looks), ([], {}))        # no tape: nothing to look at
        toc = lambda: json.loads(host.drive(0).get_data(as_text=True))["tape_drive"]["toc"]
        self.assertIsNone(toc())

        drive._tape.state = E_Tape.ONLINE
        host.reservation(0, reserve=False)
        host.beat()
        self.assertEqual((Job.queue, host.looks), ([], {}))        # released: left alone
        host.reservation(0, reserve=True)
        host.beat()
        look = host.looks[drive.id]
        self.assertEqual([(e.action, e.caller) for e in Job.queue],
                         [(a, Job.DriveCaller(drive.id)) for a in ("REWIND", "READ", "REWIND", "CHECK")])
        self.assertEqual(host.job(0).status_code, 204)             # no request of a client
        self.assertEqual(toc()["state"], "RUNNING")
        self.assertTrue(Job.Wait([e.id for e in Job.queue], 10))
        host.beat()
        self.assertIs(host.looks[drive.id], look)                   # once per tape
        self.assertEqual((look.state, look.fingerprint), ("OPEN", "tape-1"))
        seen: dict = json.loads(host.drives().get_data(as_text=True))["tape_drives"][0]["toc"]
        self.assertEqual((seen["state"], seen["fingerprint"], seen["header"]["state"], seen["messages"]), ("OPEN", "tape-1", "BLANK", []))
        self.assertEqual(toc(), seen)                                # the drive in the snapshot and as it is now

        source: str = os.path.join(self.tmp, "in")
        os.makedirs(source)
        with open(os.path.join(source, "a.bin"), "wb") as f:
            f.write(os.urandom(5000))
        self.assertEqual(host.write(0, {"source": source}).status_code, 202)       # no toc needed
        self.assertNotIn(drive.id, host.looks)                     # the write replaces the TOC
        host.beat()
        self.assertNotIn(drive.id, host.looks)                     # not while the drive has orders
        self.assertTrue(host.requests[drive.id][1].wait(30))
        host.beat()
        again = host.looks[drive.id]
        self.assertTrue(Job.Wait([e.id for e in again._look], 10))
        self.assertEqual((again.state, again.header["state"]), ("OPEN", "COMPLETE"))     # what the write left

        drive._tape = Tape()                        # another tape, without a TOC
        drive._tape.state = E_Tape.ONLINE
        with open(drive.path, "w") as f:
            f.write("no TOC")
        host.beat()
        failed = host.looks[drive.id]
        self.assertTrue(Job.Wait([e.id for e in failed._look], 10))
        host.beat()
        self.assertIs(host.looks[drive.id], failed)                 # not asked again and again
        self.assertEqual((toc()["state"], toc()["fingerprint"]), ("FAILED", ""))
        self.assertEqual(toc()["messages"], ["Cannot read the first TOC: the first tape file is not a tbkd TOC"])
        drive._tape = Tape()                        # another tape: what was found belongs to the one before
        self.assertIsNone(toc())
        print(".BA_HEARTBEAT_LOOKS")

    def test_BB_restore(self) -> None:
        """
        restore continues the look of the drive and reads nothing first: 400 for the body, a passphrase the tape does not
        take, a wrong one; 409 without a look, for a file in the target; nothing of it queued. Else queued at once, the
        job of the tape; the look stays for the next one. validate=false is taken as asked.
        """
        Log.setup("", io.StringIO())
        host = self._host()
        self._plug("nst0", "naa.5005")
        host.drive(0)                               # the first beat; no other one: the pool keeps the tape below
        os.makedirs(os.path.join(self.tmp, "tape"))
        drive = FakeTape(os.path.join(self.tmp, "tape"))
        host.pool.drives[0] = drive
        with open(os.path.join(drive.directory, "0"), "w") as f:
            f.write(blankToc(drive))
        source: str = os.path.join(self.tmp, "in")
        os.makedirs(source)
        for name in ("a.bin", "b.bin"):
            with open(os.path.join(source, name), "wb") as f:
                f.write(os.urandom(5000))
        write = WriteJob(source, drive, "secret")
        write.queue()
        self.assertTrue(write.wait(60))
        target: str = os.path.join(self.tmp, "out")
        body: dict = {"target": target, "passphrase": "secret"}

        said = lambda response: (response.status_code, response.get_data(as_text=True))
        self.assertEqual(host.restore(1, body).status_code, 404)
        for wrong, why in ((None, "the body is no JSON object"), ({}, "no target"), ({"target": target, "validate": "no"}, "validate must be true or false"),
                           ({"target": target, "passphrase": "secret", "source": target}, "unknown field source")):
            self.assertEqual(said(host.restore(0, wrong)), (400, "Restore refused: " + why))
        self.assertEqual(said(host.restore(0, body)), (409, "Restore refused: the leading TOC of this tape is not read yet: the heartbeat reads it, or toc"))

        self.assertEqual(host.toc(0).status_code, 202)
        self.assertTrue(Job.Wait([e.id for e in Job.queue], 10))
        look = host.looks[drive.id]
        looked: list = list(Job.queue)
        self.assertEqual(said(host.restore(0, {"target": target})), (400, "Restore refused: the tape is encrypted (AES256CTR), it needs a passphrase"))
        self.assertEqual(said(host.restore(0, {"target": target, "passphrase": "wrong"})), (400, "Restore refused: wrong passphrase"))
        with mock.patch.dict(look.header, body_cipher="NONE"):
            self.assertEqual(said(host.restore(0, body)), (400, "Restore refused: the tape is not encrypted, it takes no passphrase"))
        os.makedirs(target)
        open(os.path.join(target, "a.bin"), "w").close()
        self.assertEqual(said(host.restore(0, body)), (409, "Restore refused: 'a.bin' exists already in " + target))
        os.remove(os.path.join(target, "a.bin"))
        self.assertEqual((Job.queue, host.requests[drive.id][0]), (looked, "toc"))     # nothing of all that was queued

        response = host.restore(0, body)
        self.assertEqual(said(response), (202, "Restore queued"))
        self.assertIs(host.response, response)
        data = json.loads(host.job(0).get_data(as_text=True))
        self.assertEqual((data["request"], data["job"]["state"], data["job"]["target"], data["job"]["validate"]), ("restore", "RUNNING", target, True))
        self.assertTrue(host.requests[drive.id][1].wait(60))
        job = json.loads(host.job(0).get_data(as_text=True))["job"]
        self.assertEqual((job["state"], [f["state"] for f in job["files"]], job["messages"]), ("COMPLETED", ["IDLE", "IDLE"], []))
        for name in ("a.bin", "b.bin"):
            with open(os.path.join(source, name), "rb") as a, open(os.path.join(target, name), "rb") as b:
                self.assertEqual(a.read(), b.read())
        self.assertEqual(look.state, "OPEN")                     # the look stays for the next request

        self.assertEqual(host.restore(0, {"target": os.path.join(self.tmp, "again"), "passphrase": "secret", "validate": False}).status_code, 202)
        self.assertTrue(host.requests[drive.id][1].wait(60))
        job = json.loads(host.job(0).get_data(as_text=True))["job"]
        self.assertEqual((job["state"], job["validate"], job["messages"]), ("COMPLETED", False, [ReadJob.UNCHECKED]))
        print(".BB_RESTORE")

    def test_BC_format(self) -> None:
        """
        format needs no look and no body, it asks for nothing: refused only without a usable tape, a write protected one,
        while the drive has orders or a job of it runs. Else queued at once, a job of the drive; the heartbeat looks again
        after it and finds the BLANK TOC.
        """
        Log.setup("", io.StringIO())
        host = self._host()
        self._plug("nst0", "naa.5005")
        host.beat()
        drive = host.pool.drives[0]
        drive.rewindCommand = Command("true")
        open(drive.path, "w").close()               # the device is a file: what was on the tape
        said = lambda response: (response.status_code, response.get_data(as_text=True))
        self.assertEqual(host.format(1).status_code, 404)

        self.assertEqual(said(host.format(0)), (409, "Format refused: no tape in the drive"))
        drive._tape.state = E_Tape.ONLINE
        drive._tape.write_protect = True
        self.assertEqual(said(host.format(0)), (409, "Format refused: the tape is write protected"))
        drive._tape.write_protect = False
        Job.Add(Command("sleep 5"), runlist=Job.NewList(Job.DriveCaller(drive.id)))     # the check of a look, no step of the drive
        self.assertEqual(said(host.format(0)), (409, "Format refused: another job of the drive runs"))
        Job.Flush()
        self.assertEqual((Job.queue, host.job(0).status_code), ([], 204))

        Job.Add(Command("sleep 5"), runlist=Job.NewList(Job.host))      # a job of the host: no reason
        host.beat()
        self.assertEqual(host.looks[drive.id].state, "RUNNING")         # the heartbeat looks at the tape
        self.assertEqual(said(host.format(0)), (409, "Format refused: the drive has orders"))
        self.assertTrue(Job.Wait([e.id for e in host.looks[drive.id]._look], 10))
        self.assertEqual(host.looks[drive.id].state, "FAILED")          # no TOC: it needs a format

        response = host.format(0)
        self.assertEqual(said(response), (202, "Format queued"))
        self.assertIs(host.response, response)
        self.assertNotIn(drive.id, host.looks)                          # the format replaces the TOC
        self.assertEqual({e.caller for e in Job.queue if e.drive == drive.id}, {Job.DriveCaller(drive.id)})
        data = json.loads(host.job(0).get_data(as_text=True))
        self.assertEqual((data["request"], data["job"]["state"], data["job"]["fingerprint"]), ("format", "RUNNING", ""))
        self.assertEqual([s["id"] for s in data["job"]["steps"]], [e.id for e in Job.queue if e.drive == drive.id])
        self.assertEqual(said(host.format(0)), (409, "Format refused: the drive has orders"))
        host.beat()
        self.assertNotIn(drive.id, host.looks)                          # not while the drive has orders

        self.assertTrue(host.requests[drive.id][1].wait(30))
        job = json.loads(host.job(0).get_data(as_text=True))["job"]
        self.assertEqual((job["state"], job["header"]["state"], job["messages"]), ("COMPLETED", "BLANK", []))
        self.assertTrue(os.path.isdir(os.path.join(self.tmp, "lib", "tocs", job["fingerprint"])))     # in the library
        with mock.patch.object(FormatJob, "state", new_callable=mock.PropertyMock, return_value="RUNNING"):
            self.assertEqual(said(host.format(0)), (409, "Format refused: the job of the drive is still running"))
            host.beat()
            self.assertNotIn(drive.id, host.looks)

        host.beat()
        look = host.looks[drive.id]
        self.assertTrue(Job.Wait([e.id for e in look._look], 10))
        self.assertEqual((look.state, look.fingerprint, look.header["state"], look.messages), ("OPEN", job["fingerprint"], "BLANK", []))
        self.assertEqual(host.requests[drive.id][0], "format")          # the request stays, the look is the heartbeat's
        print(".BC_FORMAT")

    def test_BD_benchmark(self) -> None:
        """
        benchmark takes an optional body and asks for nothing: 400 for the body; 409 without a usable tape, a write
        protected one, while the drive has orders. Else queued at once, a job of the drive with the rate per block size
        and the pick; the tape needs a format after it, as the next look of the heartbeat says.
        """
        Log.setup("", io.StringIO())
        host = self._host()
        self._plug("nst0", "naa.5005")
        host.beat()
        drive = host.pool.drives[0]
        drive.rewindCommand = Command("true")
        with open(drive.path, "w") as f:            # the device is a file: a formatted tape
            f.write(blankToc(drive, "tape-1"))
        said = lambda response: (response.status_code, response.get_data(as_text=True))
        self.assertEqual(host.benchmark(1, {}).status_code, 404)
        for wrong, why in ((None, "the body is no JSON object"), ([], "the body is no JSON object"),
                           ({"seconds": "10"}, "seconds must be a whole number above 0"),
                           ({"seconds": True}, "seconds must be a whole number above 0"),
                           ({"seconds": 0}, "seconds must be a whole number above 0"),
                           ({"blocksizes": 128}, "blocksizes must be a list of whole numbers above 0"),
                           ({"blocksizes": []}, "blocksizes must be a list of whole numbers above 0"),
                           ({"blocksizes": [128, 1.5]}, "blocksizes must be a list of whole numbers above 0"),
                           ({"seconds": 20, "extra": 1}, "unknown field extra")):
            self.assertEqual(said(host.benchmark(0, wrong)), (400, "Benchmark refused: " + why))
        self.assertEqual(said(host.benchmark(0, {})), (409, "Benchmark refused: no tape in the drive"))
        drive._tape.state = E_Tape.ONLINE
        drive._tape.write_protect = True
        self.assertEqual(said(host.benchmark(0, {})), (409, "Benchmark refused: the tape is write protected"))
        drive._tape.write_protect = False
        CartridgeMemory(drive.path, drive.id).read()                    # a step of the drive
        self.assertEqual(said(host.benchmark(0, {})), (409, "Benchmark refused: the drive has orders"))
        Job.Flush()
        self.assertEqual((Job.queue, host.job(0).status_code), ([], 204))

        with mock.patch.object(BlockSizeBenchmark, "UNKNOWN_RATE", 2**14):     # 16 KiB/s: a few MiB per candidate
            host.beat()                                                 # the look of the tape, then the benchmark
            self.assertTrue(Job.Wait([e.id for e in host.looks[drive.id]._look], 10))
            self.assertEqual(host.looks[drive.id].state, "OPEN")
            response = host.benchmark(0, {"seconds": 60, "blocksizes": [256, 128]})
        self.assertEqual(said(response), (202, "Benchmark queued"))
        self.assertIs(host.response, response)
        self.assertNotIn(drive.id, host.looks)                          # the tape loses its TOC
        self.assertEqual({e.caller for e in Job.queue if e.drive == drive.id}, {Job.DriveCaller(drive.id)})
        data = json.loads(host.job(0).get_data(as_text=True))
        self.assertEqual((data["request"], data["job"]["state"], data["job"]["bytes_per_candidate"]), ("benchmark", "RUNNING", 60 * 2**14))
        steps: dict = {s["id"]: s for s in data["job"]["steps"]}       # what the 128K waits for: its rewind, and how far that is
        write: dict = steps[data["job"]["results"][1]["id"]]
        self.assertEqual((write["affects"], steps[write["depends_on"]]["action"]), ("128K", "REWIND"))
        self.assertIn("progress", steps[write["depends_on"]]["command"])
        self.assertEqual(said(host.benchmark(0, {})), (409, "Benchmark refused: the drive has orders"))

        self.assertTrue(host.requests[drive.id][1].wait(60))
        job = json.loads(host.job(0).get_data(as_text=True))["job"]
        self.assertEqual((job["state"], [r["blocksize"] for r in job["results"]]), ("COMPLETED", ["256K", "128K"]))
        self.assertIn(job["blocksize"], ("256K", "128K"))               # the pick: runs this short measure the noise
        host.beat()
        look = host.looks[drive.id]
        self.assertTrue(Job.Wait([e.id for e in look._look], 10))
        self.assertEqual(look.state, "FAILED")                          # the tape needs a format now
        self.assertEqual(host.requests[drive.id][0], "benchmark")

        with mock.patch.object(BlockSizeBenchmark, "UNKNOWN_RATE", 2**10):
            self.assertEqual(host.benchmark(0, {}).status_code, 202)    # no body: every candidate, 120 s each at the ideal rate
        job = json.loads(host.job(0).get_data(as_text=True))["job"]
        self.assertEqual((len(job["results"]), job["bytes_per_candidate"]), (len(BlockSizeBenchmark.CANDIDATES), 120 * 2**10))
        self.assertTrue(host.requests[drive.id][1].wait(60))
        print(".BD_BENCHMARK")

if __name__ == '__main__':
    unittest.main()
