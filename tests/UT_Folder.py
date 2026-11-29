import hashlib
import os
import subprocess
import tempfile
import time
import unittest

# Module imports
from backend.Checksum import ChecksumType
from backend.Encryption import E_Mode
from backend.File import FileState
from backend.Folder import Folder
from backend.Job import Job, EntryState
from backend.Spool import Spool
from backend.Tape import Tape
from backend.TapeType import E_TapeType, TapeType
from backend.TapeDrive import TapeDrive
from tests.fixtures import FakeTapeDrive


class UT_Folder(unittest.TestCase):

    """_summary_
    Tests A:
        - AA-AC: File collection, own Key/IV and Command per File, odd file names
        - AD:    Sub directories are scanned, tape order = sorted relative paths, ids start at 1
        - AE:    Encrypted Files go to the spool, named after the tape file number, and are removed once written
        - B:     Single File end-to-end via Job against a FakeTapeDrive
        - C:     Job-chain structure for checksum -> encrypt -> write -> remove the copy, the spool window, and NONE/NONE
        - D:     A failing File aborts the rest of the write
    Depdencies:
    - openssl (to build the expected ciphertext for the roundtrip check)
    - AE: a mount point, /dev/shm or TBKD_TEST_MOUNT=<mount point>
    """

    MOUNT: str = os.environ.get("TBKD_TEST_MOUNT", "/dev/shm")

    def setUp(self) -> None:
        Job.Stop()
        Job.Flush()

    def tearDown(self) -> None:
        Job.Stop()
        Job.Flush()

    def _fakeTape(self, tmp: str) -> TapeDrive:
        tape_path: str = os.path.join(tmp, "faketape.bin")
        open(tape_path, "wb").close()
        td: TapeDrive = FakeTapeDrive(path=tape_path, generic_path="")
        td.tapeOverride(Tape(TapeType.of(E_TapeType.LTO_3)))  # LTO-3, no write protect
        return td

    def _waitAll(self, entries, timeoutSec: float = 10) -> None:
        end: float = time.time() + timeoutSec
        while any(Job.Get(e).state not in Job.FINISHED for e in entries):
            if time.time() > end:
                self.fail("[FAIL] Timeout: " + str(Job.Registry()))
            Job.Refresh()
            time.sleep(.01)

    def test_AA_collectsFiles(self) -> None:
        with tempfile.TemporaryDirectory() as src:
            for n in range(3):
                with open(os.path.join(src, f"f{n}.txt"), "w") as f:
                    f.write("data" + str(n))
            os.makedirs(os.path.join(src, "subdir"))  # an empty directory is not a file

            folder: Folder = Folder(src, ChecksumType.SHA256, E_Mode.NONE)

            self.assertEqual(len(folder.files), 3)
            self.assertEqual({f.path.name for f in folder.files}, {"f0.txt", "f1.txt", "f2.txt"})
        print(".AA_COLLECTS_FILES")

    def test_AB_ownKeyPerFile(self) -> None:
        with tempfile.TemporaryDirectory() as src:
            for n in range(2):
                with open(os.path.join(src, f"f{n}.txt"), "w") as f:
                    f.write("data" + str(n))

            folder: Folder = Folder(src, ChecksumType.SHA256, E_Mode.AES256CBC)

            self.assertEqual(len(folder.files), 2)
            a, b = (f.encryption_scheme for f in folder.files)
            self.assertNotEqual(a.key.value, b.key.value)       # every File has its own Key ...
            self.assertNotEqual(a.key.iv, b.key.iv)             # ... and its own IV
            self.assertEqual(a.mode, E_Mode.AES256CBC)          # the mode comes from the Folder
            self.assertEqual(b.mode, E_Mode.AES256CBC)
            self.assertIsNot(a.cmd, b.cmd)                      # independent Commands for Job
        print("AB_OWN_KEY")

    def test_AC_oddFileNames(self) -> None:
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as dst:
            names = {"with space.txt", "it's.txt"}
            for name in names:
                with open(os.path.join(src, name), "w") as f:
                    f.write(name)

            folder: Folder = Folder(src, ChecksumType.SHA256, E_Mode.AES256CBC)
            self.assertEqual({f.path.name for f in folder.files}, names)

            entries = folder.queueWrite(self._fakeTape(dst))
            self._waitAll(entries)

            for entry, file in zip(entries, folder.files):
                self.assertEqual(Job.Get(entry).state, EntryState.COMPLETED)
                self.assertEqual(file.cksum.value, hashlib.sha256(file.path.name.encode()).hexdigest())
                key: str = file.encryption_scheme.key.value
                self.assertNotIn(key, str(Job.Get(entry)))  # the key is not part of any command
                self.assertNotIn(key, str(Job.Get(Job.Get(entry).dependsOn)))
        print("AC_ODD_FILE_NAMES")

    def test_AD_recursiveAndOrdered(self) -> None:
        with tempfile.TemporaryDirectory() as src:
            for rel in ["z.txt", "m.txt", "a/b.txt", "a/a.txt", "a/deep/x.txt"]:
                os.makedirs(os.path.dirname(os.path.join(src, rel)), exist_ok=True)
                with open(os.path.join(src, rel), "w") as f:
                    f.write(rel)

            folder: Folder = Folder(src, ChecksumType.NONE, E_Mode.NONE)

            # the largest first (the content is the name: 12, 7, 7, 5, 5 bytes), equal sizes by path
            self.assertEqual([f.path.relPath for f in folder.files],
                             ["a/deep/x.txt", "a/a.txt", "a/b.txt", "m.txt", "z.txt"])
            self.assertEqual([f.id for f in folder.files], [1, 2, 3, 4, 5])     # tape file 0 is the TOC
            self.assertEqual(folder.files[0].path.parent, os.path.join(src, "a", "deep"))
            self.assertEqual(folder.files[0].path.context, src)
        print("AD_RECURSIVE_ORDERED")

    def test_AF_incompleteScan(self) -> None:
        """What cannot be read would be missing on the tape without a word: the Folder refuses"""
        with tempfile.TemporaryDirectory() as src:
            with self.assertRaises(SystemError):
                Folder(os.path.join(src, "missing"))

            if os.geteuid() != 0:           # root reads everything
                locked: str = os.path.join(src, "locked")
                os.makedirs(locked)
                os.chmod(locked, 0)
                try:
                    with self.assertRaises(SystemError) as caught:
                        Folder(src)
                    self.assertIn("locked", str(caught.exception))
                finally:
                    os.chmod(locked, 0o700)
        print("AF_INCOMPLETE_SCAN")

    @unittest.skipUnless(os.path.ismount(MOUNT), "needs a mount point: /dev/shm or TBKD_TEST_MOUNT")
    def test_AE_spool(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src: str = os.path.join(tmp, "src")
            os.makedirs(src)
            with open(os.path.join(src, "f.txt"), "w") as f:
                f.write("data")

            spool: Spool = Spool(self.MOUNT, "ut-folder")
            spool.create()
            try:
                folder: Folder = Folder(src, ChecksumType.NONE, E_Mode.AES256CBC)
                entries = folder.queueWrite(self._fakeTape(tmp), spool=spool)
                self._waitAll(entries)

                self.assertEqual(Job.Get(entries[0]).state, EntryState.COMPLETED)
                self.assertEqual(os.listdir(spool.path), [])                         # the copy went to the tape and is gone
                self.assertGreater(os.path.getsize(os.path.join(tmp, "faketape.bin")), 0)
                self.assertEqual(os.listdir(src), ["f.txt"])                         # the original stays, nothing next to it
            finally:
                spool.remove()
        print("AE_SPOOL")

    def test_BA_singleFileRoundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as dst:
            content: bytes = os.urandom(2048)
            src_path: str = os.path.join(src, "payload.bin")
            with open(src_path, "wb") as f:
                f.write(content)

            folder: Folder = Folder(src, ChecksumType.SHA256, E_Mode.AES256CBC)
            key = folder.files[0].encryption_scheme.key
            td: TapeDrive = self._fakeTape(dst)

            entries = folder.queueWrite(td)
            Job.Work(20)
            self._waitAll(entries)
            Job.Stop()

            self.assertEqual(Job.Get(entries[0]).state, EntryState.COMPLETED)
            self.assertEqual(folder.files[0].state, FileState.IDLE)     # derived from the Job entries, no finalize step
            self.assertEqual(folder.files[0].cksum.value, hashlib.sha256(content).hexdigest())

            with open(td.path, "rb") as f:
                on_tape: bytes = f.read()
            self.assertNotEqual(on_tape, content)  # sanity: it really is encrypted, not plaintext

            # Decrypt what actually ended up "on tape" with the Key/IV of the File and compare to the original.
            # (openssl -pbkdf2 salts every encryption run, so two independent encrypt runs never produce
            # byte-identical ciphertext even with the same key/iv - only the roundtrip is deterministic.)
            decrypted: str = os.path.join(dst, "roundtrip.plain")
            subprocess.run(
                f"openssl aes-256-cbc -pbkdf2 -d -iv {key.iv} -k {key.value} "
                f"-in '{td.path}' -out '{decrypted}'",
                shell=True, check=True)

            with open(decrypted, "rb") as f:
                self.assertEqual(f.read(), content)
        print("BA_SINGLE_FILE_ROUNDTRIP")

    def test_CA_chainStructure(self) -> None:
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as dst:
            for n in range(Folder.SPOOL_FILES + 1):
                with open(os.path.join(src, f"f{n}.txt"), "w") as f:
                    f.write("x" * 100)

            folder: Folder = Folder(src, ChecksumType.SHA256, E_Mode.AES256CBC)
            td: TapeDrive = self._fakeTape(dst)

            entries = folder.queueWrite(td)
            self.assertEqual(len(entries), Folder.SPOOL_FILES + 1)

            for n, last_id in enumerate(entries):
                remove_entry = Job.Get(last_id)                             # the last step of a File: the encrypted copy goes
                self.assertTrue(remove_entry.command.cmd.startswith("rm -- "))
                self.assertTrue(remove_entry.always)                        # also after an abort
                write_entry = Job.Get(remove_entry.dependsOn)
                self.assertEqual(write_entry.tape, td.path)
                encrypt_entry = Job.Get(write_entry.dependsOn)
                self.assertIn("openssl", encrypt_entry.command.cmd)
                # the encryption does not run ahead of the drive: it waits for the removal SPOOL_FILES before it
                self.assertEqual(encrypt_entry.waitFor, [entries[n - Folder.SPOOL_FILES]] if n >= Folder.SPOOL_FILES else [])
                checksum_entry = Job.Get(encrypt_entry.dependsOn)
                self.assertIn("openssl sha256", checksum_entry.command.cmd)
                self.assertEqual(checksum_entry.dependsOn, "")

            self._waitAll(entries)
            Job.Stop()
        print("CA_CHAIN_STRUCTURE")

    def test_CB_noChecksumNoEncryption(self) -> None:
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as dst:
            src_path: str = os.path.join(src, "plain.txt")
            with open(src_path, "w") as f:
                f.write("plaintext, no checksum, no encryption")

            folder: Folder = Folder(src, ChecksumType.NONE, E_Mode.NONE)
            td: TapeDrive = self._fakeTape(dst)

            entries = folder.queueWrite(td)
            write_entry = Job.Get(entries[0])
            self.assertEqual(write_entry.dependsOn, "")  # nothing to depend on
            self.assertIn("if='" + src_path + "'", write_entry.command.cmd)  # reads the plain file directly

            self._waitAll(entries)
            Job.Stop()

            with open(src_path, "rb") as f:
                expected = f.read()
            with open(td.path, "rb") as f:
                on_tape = f.read()
            self.assertEqual(on_tape, expected)
        print("CB_NO_CKSUM_NO_ENC")

    def test_DA_failedFileAbortsWrite(self) -> None:
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as dst:
            for n in range(3):
                with open(os.path.join(src, f"f{n}.txt"), "w") as f:
                    f.write("data" + str(n))

            folder: Folder = Folder(src, ChecksumType.SHA256, E_Mode.AES256CBC)
            os.remove(folder.files[1].path.path)    # the second File vanishes before it is processed

            Job.limit = 1                           # one after the other, so the outcome is fixed
            entries = folder.queueWrite(self._fakeTape(dst), runlist="write-1")
            self._waitAll(entries)
            Job.limit = Job.DEFAULT_THREADLIMIT

            self.assertEqual(Job.Get(entries[0]).state, EntryState.COMPLETED)   # was on its way already, its copy is removed
            self.assertFalse(os.path.exists(folder.files[0].cryptPath))
            self.assertEqual(Job.Get(entries[1]).state, EntryState.FAILED)
            self.assertEqual(Job.Get(entries[2]).state, EntryState.FAILED)      # aborted ...
            self.assertFalse(folder.files[2].cksum.cmd.didRun)                  # ... before anything ran
            self.assertEqual([f.state for f in folder.files], [FileState.IDLE, FileState.ERROR, FileState.ERROR])
        print("DA_FAILED_FILE_ABORTS")


if __name__ == '__main__':
    print("UT_Folder:")
    unittest.main()
