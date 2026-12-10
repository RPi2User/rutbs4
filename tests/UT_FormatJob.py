import os
import tempfile
import unittest
from unittest import mock

from backend.CartridgeMemory import CartridgeMemory
from backend.Command import Command
from backend.FormatJob import FormatJob
from backend.Job import EntryState, Job, JobBusy
from backend.TD_Ioctl import TD_Error
from backend.TableOfContent import TableOfContent
from backend.Tape import Tape
from backend.TapeType import E_TapeType, TapeType
import tests.UT_ReadJob as readjob     # the module, not its tests: unittest would run those again
import tests.UT_Tape as tape


class BrokenTape(readjob.FakeTape):

    "A tape that takes no write: dd cannot open the device"

    def Write(self, source: str = "", *a, **k) -> str:
        self.path = os.path.join(self.directory, "missing", "x")
        return readjob.FakeTapeDrive.Write(self, source, *a, **k)


class UT_FormatJob(unittest.TestCase):

    """Scenarios and reasons: docs/tests/UT_FormatJob.md."""

    def setUp(self) -> None:
        Job.Stop()
        Job.Flush()
        Job.limit = 2

    def tearDown(self) -> None:
        Job.Flush()
        Job.limit = Job.DEFAULT_THREADLIMIT

    def _tape(self, tmp: str, chip: tape.FakeChip, kind: type = readjob.FakeTape, name: str = "tape") -> readjob.FakeTape:
        os.makedirs(os.path.join(tmp, name))
        td: readjob.FakeTape = kind(os.path.join(tmp, name))
        td._tape.cartridgeMemory = CartridgeMemory("/dev/null", td.id, ioctl=chip)
        td.tape.cartridgeMemory.read()          # what requireTape() queues on a real drive
        return td

    def _chipWith(self, fingerprint: str) -> tape.FakeChip:
        return tape.FakeChip(tape.UT_Tape._answer(tape.UT_Tape._attr(0x0803, 0x02, fingerprint.encode().ljust(160, b"\0"))))

    def _emptyChip(self) -> tape.FakeChip:
        return tape.FakeChip(tape.UT_Tape._answer(b""))

    def _format(self, td: readjob.FakeTape, tocDir: str = "") -> FormatJob:
        job: FormatJob = FormatJob(td, tocDir)
        job.queue()
        self.assertTrue(job.wait(60))
        return job

    def _leading(self, td: readjob.FakeTape) -> dict:
        with open(os.path.join(td.directory, "0")) as f:
            return TableOfContent.readHeader(f.read())

    def test_A_queuedNotWaited(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td: readjob.FakeTape = self._tape(tmp, tape.FakeChip(fail="SCSI command 0x8c refused"))
            job: FormatJob = FormatJob(td)
            self.assertEqual(job.state, "NEW")
            self.assertEqual(len(job.queue()), 4)               # rewind, TOC, rewind, check: nothing has run
            self.assertEqual((job.state, job.fingerprint, job.header), ("RUNNING", "", {}))
            self.assertEqual(Job.lists[job.runlist], Job.DriveCaller(td.id))     # a list of the drive
            self.assertRaises(RuntimeError, job.queue)          # only once
            self.assertTrue(job.wait(60))

            self.assertEqual(job.state, "COMPLETED", str(job))
            self.assertRegex(job.fingerprint, r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
            self.assertEqual(self._leading(td), job.header)
            self.assertEqual((job.header["fingerprint"], job.header["state"], job.header["body_cipher"]), (job.fingerprint, "BLANK", "NONE"))
            self.assertFalse(os.path.exists(os.path.join(td.directory, "1")))
            done: dict = job._asdict()
            self.assertEqual(done, {"runlist": job.runlist, "state": "COMPLETED", "drive": td.id, "fingerprint": job.fingerprint,
                                    "header": job.header, "messages": [], "steps": [e._asdict() for e in job._steps]})
            steps: list = done["steps"]                         # each with its parents: the TOC follows the first rewind
            self.assertEqual([s["action"] for s in steps], ["REWIND", "WRITE", "REWIND", "CHECK"])
            self.assertEqual((steps[1]["affects"], steps[3]["affects"]), ("first TOC", "cartridge memory"))
            self.assertEqual((steps[1]["depends_on"], steps[3]["wait_for"]), (steps[0]["id"], [steps[2]["id"]]))

            Job.NewList(Job.DriveCaller(td.id))                 # the next job of the drive: the format keeps what it did
            self.assertFalse(set(job.entries) & set(Job.Registry(td.id)))
            self.assertEqual((job.state, job._asdict()), ("COMPLETED", done))
        print(".A_QUEUED")

    def test_B_library(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td: readjob.FakeTape = self._tape(tmp, tape.FakeChip(fail="refused"))
            job: FormatJob = self._format(td, os.path.join(tmp, "lib"))
            kept: list = os.listdir(os.path.join(tmp, "lib", job.fingerprint))
            self.assertEqual(len(kept), 1)
            self.assertTrue(kept[0].endswith(".leading.json"))
        print(".B_LIBRARY")

    def test_C_theChip(self) -> None:
        "an empty chip gets the fingerprint of the TOC, after it; a chip that holds something is never written"
        with tempfile.TemporaryDirectory() as tmp:
            chip: tape.FakeChip = self._emptyChip()
            td: readjob.FakeTape = self._tape(tmp, chip)
            job: FormatJob = self._format(td)
            self.assertEqual((job.state, job.messages), ("COMPLETED", []))
            self.assertEqual([values[2] for _, values in chip.written], [job.fingerprint])
            self.assertEqual(td.tape.cartridgeMemory.fingerprint, job.fingerprint)
            self.assertEqual(len(job.entries), 4)               # the write of the chip is not one of them, the job waited for it
            steps: list = job._asdict()["steps"]                # but it is a step of the job, after the check that queued it
            self.assertEqual([s["id"] for s in steps], job.entries + [job._chip.id])
            self.assertEqual((steps[4]["state"], steps[4]["runlist"]), ("COMPLETED", job.runlist))

            td.position = 0
            again: FormatJob = self._format(td)
            self.assertEqual(again.fingerprint, job.fingerprint)    # kept
            self.assertEqual(len(chip.written), 1)

        for held, kept in (("chip-fingerprint", True), ("a label somebody wrote", False)):
            with tempfile.TemporaryDirectory() as tmp:
                chip = self._chipWith(held)
                td = self._tape(tmp, chip)
                job = self._format(td)
                self.assertEqual(job.state, "COMPLETED")
                self.assertEqual(job.fingerprint == held, kept)
                self.assertEqual(len(job._asdict()["messages"]), 0 if kept else 1)
                self.assertEqual(chip.written, [])
            Job.Flush()
        print(".C_CHIP")

    def test_D_aChipThatTakesNothing(self) -> None:
        def refuse(device: str, values: list) -> None:
            raise TD_Error(1, "writeattr refused")

        for write, said in ((refuse, "took no fingerprint"), (lambda device, values: None, "did not keep")):
            with tempfile.TemporaryDirectory() as tmp:
                chip: tape.FakeChip = self._emptyChip()
                td: readjob.FakeTape = self._tape(tmp, chip)
                with mock.patch.object(chip, "writeAttributes", side_effect=write):
                    job: FormatJob = self._format(td)
                self.assertEqual(job.state, "COMPLETED", str(job))     # the chip is optional
                self.assertEqual(self._leading(td)["fingerprint"], job.fingerprint)
                messages: list = job._asdict()["messages"]
                self.assertEqual(len(messages), 1, messages)
                self.assertIn(said, messages[0])
            Job.Flush()
        print(".D_CHIP_TAKES_NOTHING")

    def test_E_notWritten(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chip: tape.FakeChip = self._emptyChip()
            td: readjob.FakeTape = self._tape(tmp, chip, BrokenTape)
            job: FormatJob = self._format(td, os.path.join(tmp, "lib"))
            self.assertEqual(job.state, "FAILED")
            messages: list = job._asdict()["messages"]
            self.assertEqual(len(messages), 1, messages)
            self.assertIn("missing", messages[0])                  # what dd said
            self.assertEqual(chip.written, [])                     # the chip only follows a TOC on the tape
            self.assertFalse(os.path.exists(os.path.join(tmp, "lib")))
        print(".E_NOT_WRITTEN")

    def test_F_refusals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td: readjob.FakeTape = self._tape(tmp, tape.FakeChip(fail="refused"))
            td.tapeOverride(Tape())
            self.assertRaisesRegex(ValueError, "No tape", FormatJob(td).queue)
            td.tapeOverride(Tape(TapeType.of(E_TapeType.LTO_8), write_protect=True))
            self.assertRaisesRegex(ValueError, "write protected", FormatJob(td).queue)
            td.tapeOverride(Tape(TapeType.of(E_TapeType.LTO_8)))

            Job.Add(Command("sleep 5"), runlist=Job.NewList(Job.DriveCaller(td.id)))     # a look of the drive runs
            Job.Refresh()
            self.assertRaises(JobBusy, FormatJob(td).queue)
            Job.Flush()
            self.assertEqual(os.listdir(td.directory), [])
        print(".F_REFUSALS")

    def test_G_sideBySide(self) -> None:
        "two drives format at once, and a job of the host stops neither"
        with tempfile.TemporaryDirectory() as tmp:
            a: readjob.FakeTape = self._tape(tmp, tape.FakeChip(fail="refused"), name="a")
            b: readjob.FakeTape = self._tape(tmp, tape.FakeChip(fail="refused"), name="b")
            b.wwid = "fake-b"                   # another drive: its own queue
            Job.Add(Command("sleep 5"), runlist=Job.NewList(Job.host))
            jobs: list = [FormatJob(a), FormatJob(b)]
            for job in jobs:
                job.queue()
            for job in jobs:
                self.assertTrue(job.wait(60))
            self.assertEqual([job.state for job in jobs], ["COMPLETED", "COMPLETED"])
            self.assertNotEqual(jobs[0].fingerprint, jobs[1].fingerprint)
        print(".G_SIDE_BY_SIDE")

    def test_H_cancelAndAbort(self) -> None:
        "a request ends the format: a cancel still rewinds, an abort only ends; the chip gets nothing, the tape needs a format"
        for abort in (False, True):
            with tempfile.TemporaryDirectory() as tmp:
                chip: tape.FakeChip = self._emptyChip()
                td: readjob.FakeTape = self._tape(tmp, chip)
                job: FormatJob = FormatJob(td)
                job.queue()
                job._steps[0].command.cmd = "sleep 30"          # the first rewind does not end by itself
                while job._steps[0].state is not EntryState.RUNNING:
                    Job.Refresh()
                job.cancel(abort=abort)
                self.assertTrue(job.wait(60))
                ended: str = "ABORTED" if abort else "CANCELLED"
                self.assertEqual((job.state, job._asdict()["messages"]), (ended, [ended.capitalize() + " on request: the tape needs a format"]))
                closing: list = [e.state for e in job._steps if e.always]       # the rewind and the check
                self.assertEqual(closing, [EntryState.FAILED if abort else EntryState.COMPLETED] * 2)
                self.assertEqual((os.path.getsize(os.path.join(td.directory, "0")), chip.written), (0, []))     # no TOC written
                self.assertRaisesRegex(ValueError, "not running", job.cancel)
        self.assertEqual(Job.Run(Command("pgrep -x -f 'sleep 30'")).stdout, [])
        print(".H_CANCEL")


if __name__ == "__main__":
    unittest.main()
