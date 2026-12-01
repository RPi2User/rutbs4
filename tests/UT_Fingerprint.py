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
    The leading TOC decides whether a tape can be used; the fingerprint of the chip, if it carries one, is the one to keep.
    Tests A:
        - A: whatever the chip says, a tape with a leading TOC is used: of() is the chip, without one the TOC
        - B: without a chip format() writes a BLANK TOC with a random fingerprint; a second format() makes another one
        - C: no cleanly read TOC (blank tape, foreign data, a chip alone): refused, with the reason
        - D: an empty chip gets the new fingerprint, the next format keeps it
        - E: nothing is written to an unformatted tape; a formatted one cannot be restored
        - F: format, write: the TOCs of the write carry the formatted fingerprint
        - G: an empty chip that does not take it stops nothing
        - H: a chip that holds something is never written
        - I: formatted and written without the chip, then with it: the restore says so, the write takes that of the chip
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

    def test_A_theTocDecides(self) -> None:
        for chip, expected, said in ((self._chipWith("toc-fingerprint"), "toc-fingerprint", 0),
                                     (self._chipWith("chip-fingerprint"), "chip-fingerprint", 1),
                                     (tape.FakeChip(fail="refused"), "toc-fingerprint", 0),
                                     (self._emptyChip(), "toc-fingerprint", 0),
                                     (self._chipWith("../no name"), "toc-fingerprint", 0)):
            with tempfile.TemporaryDirectory() as tmp:
                td: readjob.FakeTape = self._tape(tmp, chip)
                td.tape.cartridgeMemory.read()
                self._put(td, blankToc(td, "toc-fingerprint"))
                self.assertEqual(Fingerprint.of(td), expected)
                td.position = 0
                job: ReadJob = ReadJob(td, os.path.join(tmp, "out"))
                self.assertEqual(job.open()["fingerprint"], "toc-fingerprint")
                self.assertEqual((job.state, len(job.messages)), ("OPEN", said), job.messages)
            Job.Flush()
        print("A_THE_TOC_DECIDES")

    def _emptyChip(self) -> tape.FakeChip:
        return tape.FakeChip(tape.UT_Tape._answer(b""))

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

    def test_D_emptyChipGetsOne(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chip: tape.FakeChip = self._emptyChip()
            td: readjob.FakeTape = self._tape(tmp, chip)
            td.tape.cartridgeMemory.read()
            fingerprint: str = Fingerprint.format(td)
            self.assertEqual(fingerprint, chip.written[0][1][2])
            self.assertEqual(Fingerprint.of(td), fingerprint)
            td.position = 0
            self.assertEqual(Fingerprint.format(td), fingerprint)       # kept
            self.assertEqual(len(chip.written), 1)
        print("D_EMPTY_CHIP_GETS_ONE")

    def test_G_emptyChipThatTakesNothing(self) -> None:
        def refuse(device: str, values: list) -> None:
            raise TD_Error(1, "writeattr refused")

        for write in (refuse, lambda device, values: None):       # refused, or silently ignored
            with tempfile.TemporaryDirectory() as tmp:
                chip: tape.FakeChip = self._emptyChip()
                td: readjob.FakeTape = self._tape(tmp, chip)
                td.tape.cartridgeMemory.read()
                with mock.patch.object(chip, "writeAttributes", side_effect=write):
                    fingerprint: str = Fingerprint.format(td)
                self.assertRegex(fingerprint, r"^[0-9a-f-]{36}$")
                td.position = 0
                self.assertEqual(Fingerprint.of(td), fingerprint)
            Job.Flush()
        print("G_EMPTY_CHIP_TAKES_NOTHING")

    def test_H_aChipWithSomethingIsNeverWritten(self) -> None:
        for held in ("chip-fingerprint", "a label somebody wrote"):
            with tempfile.TemporaryDirectory() as tmp:
                chip: tape.FakeChip = self._chipWith(held)
                td: readjob.FakeTape = self._tape(tmp, chip)
                td.tape.cartridgeMemory.read()
                fingerprint: str = Fingerprint.format(td)
                self.assertEqual(fingerprint == held, held == "chip-fingerprint", fingerprint)
                self.assertEqual(chip.written, [])
            Job.Flush()
        print("H_CHIP_IS_NEVER_OVERWRITTEN")

    def test_I_writtenWithoutTheChipThenWithIt(self) -> None:
        "drive A cannot reach the chip, drive B can; one cartridge"
        with tempfile.TemporaryDirectory() as tmp:
            a: readjob.FakeTape = self._tape(tmp, tape.FakeChip(fail="refused"))
            b: readjob.FakeTape = readjob.FakeTape(a.directory)
            b._tape.cartridgeMemory = CartridgeMemory("/dev/null", b.id, ioctl=self._chipWith("fingerprint-B"))
            b.tape.cartridgeMemory.read()
            src: str = os.path.join(tmp, "in")
            os.makedirs(src)
            open(os.path.join(src, "a"), "w").write("a" * 1000)

            def write(td: readjob.FakeTape) -> str:
                td.position = 0
                job: WriteJob = WriteJob(src, td, self.PASSPHRASE)
                job.queue()
                self.assertTrue(job.wait(60))
                self.assertEqual(job.state, "COMPLETED", str(job))
                return job.toc.header.fingerprint

            def restore(td: readjob.FakeTape, target: str) -> ReadJob:
                td.position = 0
                job: ReadJob = ReadJob(td, os.path.join(tmp, target))
                job.open()
                job.queue(self.PASSPHRASE)
                self.assertTrue(job.wait(60))
                self.assertEqual(job.state, "COMPLETED", str(job))
                return job

            first: str = Fingerprint.format(a)
            self.assertEqual(write(a), first)
            said: list = restore(b, "out-1").messages
            self.assertEqual(len(said), 1, said)
            self.assertIn(first, said[0])
            self.assertIn("fingerprint-B", said[0])
            self.assertEqual(write(b), "fingerprint-B")                 # corrected
            self.assertEqual(restore(b, "out-2").messages, [])
            self.assertEqual(write(a), "fingerprint-B")                 # and kept without the chip
        print("I_WITHOUT_THE_CHIP_THEN_WITH_IT")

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
