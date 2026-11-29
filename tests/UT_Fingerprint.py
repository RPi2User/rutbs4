import json
import os
import tempfile
import unittest

from backend.CartridgeMemory import CartridgeMemory
from backend.Fingerprint import Fingerprint
from backend.Job import Job
from backend.ReadJob import ReadJob
from backend.TableOfContent import TableOfContent
from backend.WriteJob import WriteJob
import tests.UT_ReadJob as readjob     # the module, not its tests: unittest would run those again
import tests.UT_Tape as tape


class UT_Fingerprint(unittest.TestCase):

    """
    The identity of a tape is the known one, a write never makes one, only `format()` does.
    Tests A:
        - A: the chip has one: that is it, the tape is not read
        - B: the chip does not take it: format() writes a TOC, of() reads it back; a second format() changes it
        - C: a tape without a chip and without a TOC has none
        - D: a chip that takes it: format() writes nothing to the tape
        - E: a write without a fingerprint is refused, a formatted tape cannot be restored
        - F: format, of, write: the TOCs of the write carry the formatted fingerprint
    Depdencies:
    - openssl, a mount point for the spool: /dev/shm, or TBKD_TEST_MOUNT=<mount point>
    """

    MOUNT: str = os.environ.get("TBKD_TEST_MOUNT", "/dev/shm")
    PASSPHRASE: str = "passphrase"

    def setUp(self) -> None:
        Job.Stop()
        Job.Flush()
        Job.limit = 2

    def tearDown(self) -> None:
        Job.Flush()
        Job.limit = Job.DEFAULT_THREADLIMIT

    def _tape(self, tmp: str, chip: tape.FakeChip) -> readjob.FakeTape:
        if not os.path.ismount(self.MOUNT):
            self.skipTest(self.MOUNT + " is not a mount")
        os.makedirs(os.path.join(tmp, "tape"))
        td: readjob.FakeTape = readjob.FakeTape(os.path.join(tmp, "tape"))
        td._tape.cartridgeMemory = CartridgeMemory("/dev/null", td.id, ioctl=chip)
        return td

    def _chipWith(self, fingerprint: str) -> tape.FakeChip:
        return tape.FakeChip(tape.UT_Tape._answer(tape.UT_Tape._attr(0x0803, 0x02, fingerprint.encode().ljust(160, b"\0"))))

    def test_A_chipHasIt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td: readjob.FakeTape = self._tape(tmp, self._chipWith("chip-fingerprint"))
            td.tape.cartridgeMemory.read()
            self.assertEqual(Fingerprint.of(td, self.MOUNT), "chip-fingerprint")
            self.assertEqual(td.reads, [])                          # the tape was not touched
        print("A_CHIP_HAS_IT")

    def test_B_tocCarriesItWithoutChip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td: readjob.FakeTape = self._tape(tmp, tape.FakeChip(fail="SCSI command 0x8c refused"))
            td.tape.cartridgeMemory.read()
            self.assertEqual(Fingerprint.of(td, self.MOUNT), "")    # nothing on the tape yet

            first: str = Fingerprint.format(td, self.MOUNT)
            self.assertRegex(first, r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
            with open(os.path.join(td.directory, "0")) as f:
                header: dict = TableOfContent.readHeader(f.read())
            self.assertEqual((header["fingerprint"], header["state"]), (first, "FORMATTED"))
            self.assertFalse(os.path.exists(os.path.join(td.directory, "1")))
            self.assertEqual(Fingerprint.of(td, self.MOUNT), first)     # read back from the first TOC, again and again
            self.assertEqual(Fingerprint.of(td, self.MOUNT), first)

            td.position = 0
            second: str = Fingerprint.format(td, self.MOUNT)            # only an explicit format changes it
            self.assertNotEqual(second, first)
            self.assertEqual(Fingerprint.of(td, self.MOUNT), second)
        print("B_TOC_CARRIES_IT")

    def test_D_chipTakesIt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chip: tape.FakeChip = tape.FakeChip()
            td: readjob.FakeTape = self._tape(tmp, chip)
            fingerprint: str = Fingerprint.format(td, self.MOUNT)
            self.assertEqual(fingerprint, chip.written[0][1][2])
            self.assertEqual(os.listdir(td.directory), [])              # nothing was written to the tape itself
            self.assertEqual(Fingerprint.of(td, self.MOUNT), fingerprint)
        print("D_CHIP_TAKES_IT")

    def test_E_refusals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td: readjob.FakeTape = self._tape(tmp, tape.FakeChip(fail="refused"))
            os.makedirs(os.path.join(tmp, "in"))
            open(os.path.join(tmp, "in", "a"), "w").write("a")
            with self.assertRaisesRegex(ValueError, "format it first"):
                WriteJob(os.path.join(tmp, "in"), td, self.PASSPHRASE, self.MOUNT)
            Fingerprint.format(td, self.MOUNT)
            td.position = 0
            job: ReadJob = ReadJob(td, os.path.join(tmp, "out"), self.MOUNT)
            self.assertEqual(job.open()["state"], "FORMATTED")
            with self.assertRaisesRegex(ValueError, "formatted and holds no files"):
                job.queue("")
            self.assertFalse(os.path.exists(os.path.join(tmp, "out")))
        print("E_REFUSALS")

    def test_F_writeUsesTheFormattedOne(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td: readjob.FakeTape = self._tape(tmp, tape.FakeChip(fail="refused"))
            src: str = os.path.join(tmp, "in")
            os.makedirs(src)
            open(os.path.join(src, "a"), "w").write("a" * 1000)
            fingerprint: str = Fingerprint.format(td, self.MOUNT)
            job: WriteJob = WriteJob(src, td, self.PASSPHRASE, self.MOUNT, fingerprint=Fingerprint.of(td, self.MOUNT))
            job.queue()
            self.assertTrue(job.wait(60))
            self.assertEqual(job.state, "COMPLETED", str(job))
            with open(td.path) as f:                                # the last tape file is the last TOC
                self.assertEqual(TableOfContent.readHeader(f.read())["fingerprint"], fingerprint)
            self.assertEqual(job.toc.header.fingerprint, fingerprint)
        print("F_WRITE_USES_THE_FORMATTED_ONE")


if __name__ == "__main__":
    unittest.main()
