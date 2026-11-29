import os
import unittest

# Module imports
from backend.Encryption import *
from backend.File import File, FileState
from backend.Checksum import *
from backend.Job import Job
from backend.Tape import Tape
from backend.TapeDrive import TapeDrive
from backend.TapeType import E_TapeType, TapeType
from tests import fixtures
from tests.fixtures import FakeTapeDrive

class UT_Encryption(unittest.TestCase):

    """_summary_
    Tests A:
        - AA-AC: key generation
        - BA-BD: round trip per mode over a fake tape: Validate, Write (encrypt in the pipe), Read (decrypt in the pipe), Validate
        - CA:    round trip for every mode
        - DA-DB: wrong key shows as a mismatch (CTR) or as an error (CBC)
    The original is never touched and no encrypted file is made: the fake tape is `<path>.tape`, Read() writes `<path>.restored`.
    Depdencies:
    - openssl; the fixture is made at run time
    """

    def setUp(self) -> None:
        Job.Stop()
        Job.Flush()

    def tearDown(self) -> None:
        Job.Flush()
        for leftover in [self.PATH + ".tape", self.PATH + ".restored"]:
            if os.path.exists(leftover):
                os.remove(leftover)

    def _wait(self, *entries: str) -> None:
        self.assertTrue(Job.Wait([e for e in entries if e], 120))      # "" = a phase that had nothing to do

    @classmethod
    def setUpClass(cls) -> None:
        cls.CONTEXT = fixtures.tempdir(cls)
        cls.PATH = fixtures.raw(cls.CONTEXT + "/encryption/test.raw", 16 * 1024 * 1024)
        cls.SHA256 = fixtures.digest(cls.PATH, "sha256")

    KEY_SHORT: str =    "7b3cb4de93854612e9b376bad4911832"
    KEY_MEDIUM: str =   "9b406f953ba4591ce394f6a88b4bf365cf521b27db932a8fd07231a2a2b2b9be"
    IV: str =           "524121a28c0c9d6282176f99c13798e5"

# --- A KEYGEN ----------------------------------------------------------------

    def test_AA_keygen_short(self):
        k: Key = Key(KeyLength.short)
        try:
            self.assertEqual(k.length.name, "short")
            self.assertEqual(len(k.value), k.length.value * 2)
            self.assertEqual(len(k.iv), 32)
            self.assertNotEqual(k.value, k.iv)
        except AssertionError:
            print(k)
            raise
        print(".AA_KEYGEN_SHORT")

    def test_AB_keygen_medium(self):
        k: Key = Key(KeyLength.medium)
        try:
            self.assertEqual(k.length.name, "medium")
            self.assertTrue(len(k.value), k.length.value * 2)
            self.assertEqual(len(k.iv), 32)
            self.assertNotEqual(k.value, k.iv)
        except AssertionError:
            print(k)
            raise
        print("AB_KEYGEN_MEDIUM")

    def test_AC_keygen_hex_and_new_every_time(self):
        a: Key = Key()
        b: Key = Key()
        for key in (a, b):
            self.assertRegex(key.value, "^[0-9a-f]{64}$")
            self.assertRegex(key.iv, "^[0-9a-f]{32}$")
        self.assertNotEqual((a.value, a.iv), (b.value, b.iv))
        self.assertEqual(set(a._asdict()), {"length", "value", "iv"})
        print("AC_KEYGEN_HEX")

# --- B ENCRYPTION ------------------------------------------------------------

    def _file(self, mode: E_Mode, key: str, iv: str, length: KeyLength) -> File:
        f: File = File(1, self.PATH, self.CONTEXT)
        k: Key = Key(length)
        k.value = key
        k.iv = iv
        f.encryption_scheme = Encryption(k, mode)
        return f

    TAPE: str = ""

    def _tape(self) -> TapeDrive:
        "A regular file as the tape: the pipe `openssl | dd` and `dd | openssl` is what is tested"
        self.TAPE = self.PATH + ".tape"
        open(self.TAPE, "wb").close()
        td: TapeDrive = FakeTapeDrive(path=self.TAPE, generic_path="")
        td.tapeOverride(Tape(TapeType.of(E_TapeType.LTO_3)))
        return td

    def _roundtrip(self, f: File) -> None:
        mode: E_Mode = f.encryption_scheme.mode
        restored: str = self.PATH + ".restored"
        td: TapeDrive = self._tape()

        try:
            # 1. checksum of the plain file
            self._wait(f.Validate())
            self.assertEqual(f.state, FileState.IDLE)
            self.assertEqual(f.cksum.value, self.SHA256)

            # 2. Write: encrypted on the way, the File itself stays the original and no encrypted file is made
            self._wait(f.Write(td))
            self.assertEqual(f.state, FileState.IDLE)
            self.assertEqual(f.path.path, self.PATH)
            self.assertFalse(os.path.exists(self.PATH + ".crypt"))
            self.assertEqual(fixtures.digest(self.TAPE, "sha256") == self.SHA256, mode is E_Mode.NONE)  # is it really not the plain file anymore?

            # 3. Read back and decrypt on the way into a new file and check that we restored the correct file :3
            self._wait(f.Read(td, restored))
            self.assertEqual(f.state, FileState.IDLE)
            self.assertEqual(f.where, restored)

            self._wait(f.Validate())    # compares to the stored checksum
            self.assertEqual(f.state, FileState.IDLE)
            self.assertEqual(len(f.state_msg), 0)
            self.assertTrue(os.path.exists(restored))
        except AssertionError:
            print(f)
            raise

    def test_BA_enc_aes128cbc(self) -> None:
        self._roundtrip(self._file(E_Mode.AES128CBC, self.KEY_SHORT, self.IV, KeyLength.short))
        print("BA_AES128CBC")

    def test_BB_aes128ctr(self) -> None:
        self._roundtrip(self._file(E_Mode.AES128CTR, self.KEY_SHORT, self.IV, KeyLength.short))
        print("BB_AES128CTR")

    def test_BC_aes256cbc(self) -> None:
        self._roundtrip(self._file(E_Mode.AES256CBC, self.KEY_SHORT, self.IV, KeyLength.short))
        print("BC_AES256CBC")

    def test_BD_aes256ctr(self) -> None:
        self._roundtrip(self._file(E_Mode.AES256CTR, self.KEY_SHORT, self.IV, KeyLength.short))
        print("BD_AES256CTR")

    def test_BE_none(self) -> None:
        # NONE is a no-op: no program, no key
        scheme: Encryption = Encryption(Key(empty=True), E_Mode.NONE)
        self.assertEqual((scheme.filter(), scheme.filter(decrypt=True), scheme.env), ("", "", {}))
        self.assertEqual((scheme.key.value, scheme.key.iv), ("", ""))

        self._roundtrip(self._file(E_Mode.NONE, self.KEY_SHORT, self.IV, KeyLength.short))
        print("BE_NONE")

    def test_BF_filter(self) -> None:
        # the program of the pipe: the key is in the environment, never in the command line
        scheme: Encryption = Encryption(Key(KeyLength.medium, self.KEY_MEDIUM, self.IV), E_Mode.AES256CBC)
        self.assertEqual(scheme.filter(), "openssl aes-256-cbc -pbkdf2 -e -iv '" + self.IV + "' -pass env:TBKD_KEY")
        self.assertIn(" -d ", scheme.filter(decrypt=True))
        self.assertEqual(scheme.env, {"TBKD_KEY": self.KEY_MEDIUM})
        self.assertNotIn(self.KEY_MEDIUM, scheme.filter())
        self.assertEqual(set(scheme._asdict()), {"mode", "key"})
        print("BF_FILTER")

    def test_CA_ALL_MEDIUM(self) -> None:
        for scheme in E_Mode:
            self._roundtrip(self._file(scheme, self.KEY_MEDIUM, self.IV, KeyLength.medium))
            self.tearDown()     # next mode starts without the files of the last one
        print("CA_ALL_MEDIUM")

# --- D WRONG KEY -------------------------------------------------------------

    def _wrongKey(self, mode: E_Mode) -> File:
        f: File = self._file(mode, self.KEY_MEDIUM, self.IV, KeyLength.medium)
        td: TapeDrive = self._tape()
        self._wait(f.Validate())
        self._wait(f.Write(td))
        f.encryption_scheme.key.value = "00" * 32
        self._wait(f.Read(td, self.PATH + ".restored"))
        return f

    def test_DA_wrongKeyCTR(self) -> None:
        # CTR has no padding check, it decrypts to garbage and only the checksum notices
        f: File = self._wrongKey(E_Mode.AES256CTR)
        self.assertEqual(f.state, FileState.IDLE)

        self._wait(f.Validate())
        self.assertEqual(f.state, FileState.MISMATCH)
        self.assertEqual(f.state_msg, ["[ERROR] Checksum mismatch!"])
        with self.assertRaises(RuntimeError):
            f.Write(self._tape())     # MISMATCH is final
        print("DA_WRONG_KEY_CTR")

    def test_DB_wrongKeyCBC(self) -> None:
        # CBC notices the wrong key by itself ("bad decrypt"), so the pipe fails (pipefail) and the phase with it
        f: File = self._wrongKey(E_Mode.AES256CBC)
        self.assertEqual(f.state, FileState.ERROR)
        self.assertEqual(f.state_msg, ["[ERROR] READ failed or was not run"])
        print("DB_WRONG_KEY_CBC")


if __name__ == '__main__':
    unittest.main()
