import json
import os
import tempfile
import unittest
from unittest import mock

from backend.CartridgeMemory import CartridgeMemory
from backend.Fingerprint import Fingerprint
from backend.Job import Job, JobBusy
from backend.ReadJob import ReadJob
from backend.TD_Ioctl import TD_Error
from backend.TableOfContent import TableOfContent
from backend.WriteJob import WriteJob
import tests.UT_ReadJob as readjob     # the module, not its tests: unittest would run those again
import tests.UT_Tape as tape
from tests.fixtures import blankToc


class UT_Fingerprint(unittest.TestCase):

    """
    The identity of a tape is the one of its leading TOC, a write never makes one, only `format()` does.
    Tests A:
        - A: the chip and the TOC must hold the same fingerprint; a chip that cannot be read is not compared
        - B: format() writes a BLANK TOC, of() reads it back; a second format() changes it (here: a chip that takes nothing)
        - C: no cleanly read TOC (blank tape, foreign data, a chip alone): refused, with the reason
        - D: a chip that takes it holds the same fingerprint as the TOC
        - G: a readable chip that does not take the new one: the format fails and the tape is not touched
        - E: nothing is written to an unformatted tape; a formatted one cannot be restored
        - F: format, write: the TOCs of the write carry the formatted fingerprint
    Depdencies:
    - openssl
    """

    PASSPHRASE: str = "passphrase"

    def setUp(self) -> None:
        Job.Stop()
        Job.Flush()
        Job.limit = 2

    def tearDown(self) -> None:
        Job.Flush()
        Job.limit = Job.DEFAULT_THREADLIMIT

    def _tape(self, tmp: str, chip: tape.FakeChip) -> readjob.FakeTape:
        os.makedirs(os.path.join(tmp, "tape"))
        td: readjob.FakeTape = readjob.FakeTape(os.path.join(tmp, "tape"))
        td._tape.cartridgeMemory = CartridgeMemory("/dev/null", td.id, ioctl=chip)
        return td

    def _chipWith(self, fingerprint: str) -> tape.FakeChip:
        return tape.FakeChip(tape.UT_Tape._answer(tape.UT_Tape._attr(0x0803, 0x02, fingerprint.encode().ljust(160, b"\0"))))

    def _put(self, td: readjob.FakeTape, text: str) -> None:
        with open(os.path.join(td.directory, "0"), "w") as f:
            f.write(text)

    def test_A_chipAndTocMustMatch(self) -> None:
        for chip, why in ((self._chipWith("toc-fingerprint"), ""), (tape.FakeChip(fail="refused"), ""),
                          (self._chipWith("chip-fingerprint"), "not made properly.*chip-fingerprint"),
                          (tape.FakeChip(tape.UT_Tape._answer(b"")), "not made properly.*empty")):
            with tempfile.TemporaryDirectory() as tmp:
                td: readjob.FakeTape = self._tape(tmp, chip)
                td.tape.cartridgeMemory.read()
                self._put(td, blankToc(td, "toc-fingerprint"))
                if not why:
                    self.assertEqual(Fingerprint.of(td), "toc-fingerprint")
                else:
                    with self.assertRaisesRegex(ValueError, why):
                        Fingerprint.of(td)
                    td.position = 0
                    job: ReadJob = ReadJob(td, os.path.join(tmp, "out"))     # no source either
                    with self.assertRaisesRegex(RuntimeError, why):
                        job.open()
                    self.assertEqual(job.state, "NEW")
            Job.Flush()
        print("A_CHIP_AND_TOC_MATCH")

    def test_B_formatWritesABlankToc(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td: readjob.FakeTape = self._tape(tmp, tape.FakeChip(fail="SCSI command 0x8c refused"))
            first: str = Fingerprint.format(td)
            self.assertRegex(first, r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
            with open(os.path.join(td.directory, "0")) as f:
                header: dict = TableOfContent.readHeader(f.read())
            self.assertEqual((header["fingerprint"], header["state"]), (first, "BLANK"))
            self.assertFalse(os.path.exists(os.path.join(td.directory, "1")))
            self.assertEqual(Fingerprint.of(td), first)     # read back from the leading TOC, again and again
            self.assertEqual(Fingerprint.of(td), first)

            td.position = 0
            second: str = Fingerprint.format(td)            # only an explicit format changes it
            self.assertNotEqual(second, first)
            self.assertEqual(Fingerprint.of(td), second)
        print("B_FORMAT_WRITES_A_BLANK_TOC")

    def test_C_noCleanTocIsRefused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td: readjob.FakeTape = self._tape(tmp, self._chipWith("chip-fingerprint"))
            td.tape.cartridgeMemory.read()
            with self.assertRaisesRegex(ValueError, "Cannot read the first TOC: dd: .*Change the tape, or format it"):
                Fingerprint.of(td)                          # nothing to read, as on a blank tape; the reason is text
            self._put(td, "what somebody else wrote")
            with self.assertRaisesRegex(ValueError, "not a tbkd TOC"):
                Fingerprint.of(td)
            self._put(td, '{"header": {"format": "tbkd"}}')
            with self.assertRaisesRegex(ValueError, "has no fingerprint"):
                Fingerprint.of(td)
            with mock.patch.object(Job, "NewList", side_effect=JobBusy("busy")), self.assertRaises(JobBusy):
                Fingerprint.of(td)                          # says nothing about the tape
        print("C_NO_CLEAN_TOC")

    def test_D_chipGetsTheSame(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chip: tape.FakeChip = tape.FakeChip()
            td: readjob.FakeTape = self._tape(tmp, chip)
            fingerprint: str = Fingerprint.format(td)
            self.assertEqual(fingerprint, chip.written[0][1][2])
            self.assertEqual(os.listdir(td.directory), ["0"])
            self.assertEqual(Fingerprint.of(td), fingerprint)
        print("D_CHIP_GETS_THE_SAME")

    def test_G_chipMustTakeIt(self) -> None:
        "a chip that answers but refuses the write, or ignores it: the tape stays as it was"
        old = self._chipWith("old-fingerprint")

        def refuse(device: str, values: list) -> None:
            raise TD_Error(1, "writeattr refused")

        for write in (refuse, lambda device, values: None):
            with tempfile.TemporaryDirectory() as tmp:
                td: readjob.FakeTape = self._tape(tmp, old)
                td.tape.cartridgeMemory.read()
                with mock.patch.object(old, "writeAttributes", side_effect=write), \
                     self.assertRaisesRegex(RuntimeError, "did not take the new fingerprint, nothing was written"):
                    Fingerprint.format(td)
                self.assertEqual(os.listdir(td.directory), [])
            Job.Flush()
        print("G_CHIP_MUST_TAKE_IT")

    def test_E_refusals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td: readjob.FakeTape = self._tape(tmp, tape.FakeChip(fail="refused"))
            os.makedirs(os.path.join(tmp, "in"))
            open(os.path.join(tmp, "in", "a"), "w").write("a")
            with self.assertRaisesRegex(ValueError, "format it"):
                WriteJob(os.path.join(tmp, "in"), td, self.PASSPHRASE).queue()
            self.assertEqual(os.listdir(td.directory), [])
            Fingerprint.format(td)
            td.position = 0
            job: ReadJob = ReadJob(td, os.path.join(tmp, "out"))
            self.assertEqual(job.open()["state"], "BLANK")
            with self.assertRaisesRegex(ValueError, "blank, it holds no files"):
                job.queue("")
            self.assertFalse(os.path.exists(os.path.join(tmp, "out")))
        print("E_REFUSALS")

    def test_F_writeUsesTheFormattedOne(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td: readjob.FakeTape = self._tape(tmp, tape.FakeChip(fail="refused"))
            src: str = os.path.join(tmp, "in")
            os.makedirs(src)
            open(os.path.join(src, "a"), "w").write("a" * 1000)
            fingerprint: str = Fingerprint.format(td)
            job: WriteJob = WriteJob(src, td, self.PASSPHRASE)
            job.queue()
            self.assertTrue(job.wait(60))
            self.assertEqual(job.state, "COMPLETED", str(job))
            with open(td.path) as f:                                # the last tape file is the last TOC
                self.assertEqual(TableOfContent.readHeader(f.read())["fingerprint"], fingerprint)
            self.assertEqual(job.toc.header.fingerprint, fingerprint)
        print("F_WRITE_USES_THE_FORMATTED_ONE")


if __name__ == "__main__":
    unittest.main()
