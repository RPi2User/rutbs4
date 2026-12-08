import hashlib
import os
import tempfile
import unittest

# Module imports
from backend.Checksum import Checksum, ChecksumType
from backend.Command import Command
from backend.Encryption import E_Mode
from backend.File import File, FileState, FilePath
from backend.Job import EntryState, Job
from backend.Tape import Tape
from backend.TapeType import E_TapeType, TapeType
from backend.TapeDrive import TapeDrive
from tests import fixtures
from tests.fixtures import FakeTapeDrive

class UT_File(unittest.TestCase):

    """Scenarios and reasons: docs/tests/UT_File.md."""

    def setUp(self) -> None:
        Job.Stop()
        Job.Flush()

    def tearDown(self) -> None:
        Job.Flush()

    def _tape(self, tmp: str) -> TapeDrive:
        path: str = os.path.join(tmp, "faketape.bin")
        open(path, "wb").close()
        td: TapeDrive = FakeTapeDrive(path=path, generic_path="")
        td.tapeOverride(Tape(TapeType.of(E_TapeType.LTO_3)))
        return td

    def _source(self, tmp: str, content: bytes, mode: E_Mode) -> File:
        path: str = os.path.join(tmp, "payload.bin")
        with open(path, "wb") as f:
            f.write(content)
        file: File = File(1, path, tmp)
        file.encryption_scheme.mode = mode
        return file

    @classmethod
    def setUpClass(cls) -> None:
        cls.CONTEXT = fixtures.tempdir(cls)
        cls.AA_PATH = fixtures.raw(cls.CONTEXT + "/file/2mib.file", 2 * 1024 * 1024)
        cls.AB_TOUCH = cls.CONTEXT + "/file/delete.me"
        cls.AC_TOUCHFAIL = cls.CONTEXT + "/invalid_dir/invalid_file_name"
        cls.AD_DELETE = cls.AB_TOUCH
        cls.AE_APPEND = cls.CONTEXT + "/file/append.txt"

    FOX: str = "The quick brown fox jumps over the lazy dog"

    def test_AA_sanity(self)-> None:
        f: File = File(1, self.AA_PATH, self.CONTEXT)

        try:
            self.assertEqual(f.id, 1)
            self.assertEqual(f.size, 2097152)
            self.assertEqual(f.state, FileState.IDLE)
            self.assertEqual(len(f.state_msg), 0)
            self.assertEqual(f.path.path, self.CONTEXT + "/file/2mib.file")
            self.assertEqual(f.path.name, "2mib.file")
            self.assertEqual(f.path.context, self.CONTEXT)
            self.assertEqual(f.path.parent, self.CONTEXT + "/file")

            self.assertIsInstance(f.path, FilePath)
            self.assertIsInstance(f.cksum, Checksum)
            self.assertIsInstance(f.cmd, Command)

        except AssertionError:
            print(f)
            raise

        print(".A_SANITY")

    def test_AB_touch(self) -> None:
        f: File = File(1, self.AB_TOUCH, self.CONTEXT, True)
        try:
            self.assertEqual(f.size, 0)
            self.assertEqual(f.state, FileState.IDLE)
            self.assertEqual(len(f.state_msg), 0)
        except AssertionError:
            print(f)
            raise

        print("B_TOUCH")

    def test_AC_touchFail(self) -> None:
        # Checks if constructor raises FileNotFoundError when createFile := False (default)
        # and file (indeed) not avaiable

        with self.assertRaises(FileNotFoundError):
            f: File = File(1, self.AC_TOUCHFAIL, self.CONTEXT)

        print("C_TOUCHFAIL")

    def test_AD_Delete(self) -> None:
        f: File = File(1, self.AD_DELETE, self.CONTEXT) # file currently avail @ f.path.path

        try:
            f.remove()

            self.assertEqual(f.size, -1)
            self.assertEqual(f.state, FileState.REMOVED)
        except AssertionError:
            print(f)
            raise

        print("D_DELETE")

    def test_AE_ReadSize(self) -> None:
        """
        A file that grew behind the back of the File: readSize() takes the new size over.
        """
        f: File = File(1, self.AE_APPEND, self.CONTEXT, True)

        try:
            self.assertEqual(f.size, 0)
            with open(self.AE_APPEND, "a") as written:
                written.write(self.FOX)
            f.readSize()

            self.assertEqual(f.size, len(self.FOX))
            self.assertEqual(f.state, FileState.IDLE)

            with open(self.AE_APPEND, "a") as written:
                written.write("\nTESTSTRING")
            f.readSize()
            self.assertEqual(f.size, len(self.FOX) + 11)

            f.remove()
            str(f)

            self.assertEqual(f.size, -1)
            self.assertEqual(f.state, FileState.REMOVED)
            self.assertEqual(len(f.state_msg), 0)

        except AssertionError:
            print(f)
            raise
        print("E_APPEND")

    def test_BA_stateIsDerived(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            file: File = self._source(tmp, b"data", E_Mode.NONE)
            self.assertEqual(file.state, FileState.IDLE)

            entry: str = file.Validate()
            self.assertEqual(file.state, FileState.QUEUED)
            self.assertEqual([(phase, e.id) for phase, e in file.entries], [(FileState.CKSUM_CALC, entry)])

            self.assertTrue(Job.Wait([entry], 10))
            self.assertEqual(file.state, FileState.IDLE)
            self.assertEqual(file.cksum.value, hashlib.sha256(b"data").hexdigest())
        print("BA_STATE_DERIVED")

    def test_BI_keptAfterTheRegistryForgot(self) -> None:
        """The heartbeat may recycle a finished phase before anyone asked the file: its result still counts"""
        with tempfile.TemporaryDirectory() as tmp:
            file: File = self._source(tmp, b"data", E_Mode.NONE)
            self.assertTrue(Job.Wait([file.Validate()], 10))
            Job.Flush(killRunning=False)
            self.assertEqual(file.state, FileState.IDLE)
            self.assertEqual(file.cksum.value, hashlib.sha256(b"data").hexdigest())

            broken: File = self._source(tmp, b"data", E_Mode.NONE)
            entry: str = broken.Validate()
            os.remove(broken.path.path)         # before the checksum runs: it fails
            Job.Wait([entry], 10)
            Job.Flush(killRunning=False)
            self.assertEqual(broken.state, FileState.ERROR)

            waiting: File = self._source(tmp, b"data", E_Mode.NONE)
            waiting.Validate()                  # no scheduler in these tests: it waits
            Job.Flush()                         # unfinished: it never ends and says nothing
            self.assertEqual(waiting.state, FileState.IDLE)
        print("BI_KEPT_AFTER_THE_REGISTRY_FORGOT")

    def test_BB_nothingToDoPassesOn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            file: File = self._source(tmp, b"data", E_Mode.NONE)
            file.cksum.setType(ChecksumType.NONE)

            self.assertEqual(file.Validate(dependsOn="parent"), "parent")
            self.assertEqual(file.entries, [])
        print("BB_PASS_ON")

    def _writeAndRestore(self, tmp: str, mode: E_Mode, damage: bool) -> File:
        content: bytes = os.urandom(4096)
        td: TapeDrive = self._tape(tmp)
        file: File = self._source(tmp, content, mode)

        # forward: checksum, then encrypt and tape in one pipe
        step: str = file.Validate(runlist="write")
        step = file.Write(td, runlist="write", dependsOn=step)
        self.assertTrue(Job.Wait([step], 30))
        self.assertEqual(file.state, FileState.IDLE)
        self.assertEqual(file.cksum.value, hashlib.sha256(content).hexdigest())

        if damage:
            with open(td.path, "r+b") as f:
                f.seek(100)
                f.write(b"\xff\xff\xff\xff")

        # back: tape and decrypt in one pipe, compare with the stored checksum - queued in one go
        step = file.Read(td, os.path.join(tmp, "restored.bin"), runlist="read")
        step = file.Validate(runlist="read", dependsOn=step)
        self.assertTrue(Job.Wait([step], 30))

        if not damage:
            with open(os.path.join(tmp, "restored.bin"), "rb") as f:
                self.assertEqual(f.read(), content)
        return file

    def test_BC_tapeAndBack(self) -> None:
        for mode in [E_Mode.NONE, E_Mode.AES256CBC, E_Mode.AES128CTR]:
            with tempfile.TemporaryDirectory() as tmp:
                file: File = self._writeAndRestore(tmp, mode, damage=False)
                self.assertEqual(file.state, FileState.IDLE, mode.name)
                self.assertEqual(file.state_msg, [])
        print("BC_TAPE_AND_BACK")

    def test_BD_damagedTape(self) -> None:
        for mode in [E_Mode.NONE, E_Mode.AES128CTR]:      # CBC would already fail to decrypt, see UT_Encryption
            with tempfile.TemporaryDirectory() as tmp:
                file: File = self._writeAndRestore(tmp, mode, damage=True)
                self.assertEqual(file.state, FileState.MISMATCH, mode.name)
        print("BD_DAMAGED_TAPE")

    def test_BG_noCopyOriginalStays(self) -> None:
        for mode in [E_Mode.NONE, E_Mode.AES256CBC]:
            with tempfile.TemporaryDirectory() as tmp:
                td: TapeDrive = self._tape(tmp)
                file: File = self._source(tmp, b"data", mode)
                step: str = file.Write(td, runlist="write", dependsOn=file.Validate(runlist="write"))
                self.assertTrue(Job.Wait([step], 30), mode.name)
                self.assertEqual(Job.Get(step).state, EntryState.COMPLETED, mode.name)
                self.assertTrue(os.path.exists(file.path.path), mode.name)      # the original stays
                self.assertEqual(sorted(os.listdir(tmp)), ["faketape.bin", "payload.bin"], mode.name)   # no encrypted copy anywhere
                with open(td.path, "rb") as tape:
                    self.assertEqual(tape.read() == b"data", mode is E_Mode.NONE, mode.name)    # the tape holds the ciphertext
                self.assertEqual(file.state, FileState.IDLE, mode.name)
        print("BG_NO_COPY_ORIGINAL_STAYS")

    def test_BH_checksumInTheStream(self) -> None:
        for mode, damage, wrong in [(E_Mode.NONE, False, False), (E_Mode.AES256CBC, False, False), (E_Mode.NONE, False, True), (E_Mode.AES128CTR, True, False)]:
            with tempfile.TemporaryDirectory() as tmp:
                td: TapeDrive = self._tape(tmp)
                content: bytes = os.urandom(300000)
                file: File = self._source(tmp, content, mode)
                self.assertTrue(Job.Wait([file.Write(td, runlist="write", dependsOn=file.Validate(runlist="write"))], 30))
                if damage:
                    with open(td.path, "r+b") as f:
                        f.seek(100)
                        f.write(b"\xff\xff\xff\xff")

                restored: str = os.path.join(tmp, "restored.bin")
                read: str = file.Read(td, restored, runlist="read", checksum=True)
                self.assertIn("tee ", Job.Get(read).command.cmd)
                file.cksum.validation_target = "0" * 64 if wrong else file.cksum.value
                compare: str = file.Validate(runlist="read", dependsOn=read, targetLater=True)
                self.assertTrue(Job.Wait([compare], 30))
                self.assertEqual(Job.Get(compare).command.cmd, "true")          # the file is not read a second time
                self.assertEqual(file.state, FileState.MISMATCH if wrong or damage else FileState.IDLE, mode.name)
                if not (wrong or damage):
                    with open(restored, "rb") as f:
                        self.assertEqual(f.read(), content, mode.name)
        print("BH_CHECKSUM_IN_THE_STREAM")

    def test_BF_unknownSize(self) -> None:
        """A file whose size is unknown must not become an empty one, which has no tape file at all"""
        with tempfile.TemporaryDirectory() as tmp:
            file: File = self._source(tmp, b"data", E_Mode.NONE)
            os.remove(file.path.path)
            with self.assertRaises(OSError):
                file.readSize()
            self.assertEqual((file.size, file.state), (4, FileState.ERROR))
        print("BF_UNKNOWN_SIZE")

    def test_BE_refusals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            file: File = self._source(tmp, b"data", E_Mode.AES256CBC)
            td: TapeDrive = self._tape(tmp)

            file.Validate()
            with self.assertRaises(RuntimeError):
                file.Validate()                 # the first checksum has not run yet

            Job.Flush()
            fresh: File = self._source(tmp, b"data", E_Mode.NONE)
            fresh.state = FileState.ERROR       # final: no further phase
            with self.assertRaises(RuntimeError):
                fresh.Validate()
        print("BE_REFUSALS")


if __name__ == '__main__':
    unittest.main()