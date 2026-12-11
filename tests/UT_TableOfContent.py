import json
import os
import tempfile
import unittest

# Module imports
from backend.Checksum import ChecksumType
from backend.Encryption import E_Mode
from backend.Folder import Folder
from backend.TableOfContent import TableOfContent, TOC_Header, TOC_State, TOC_WrongPassphrase
from backend.Tape import Tape
from backend.TapeType import E_TapeType, TapeType
from backend.TapeDrive import TapeDrive
from tests.fixtures import FakeTapeDrive
from backend.Version import Version


class UT_TableOfContent(unittest.TestCase):

    """Scenarios and reasons: docs/tests/UT_TableOfContent.md."""

    PASSPHRASE: str = "correct horse battery staple"

    def _toc(self, tmp: str) -> TableOfContent:
        src: str = os.path.join(tmp, "src")
        os.makedirs(os.path.join(src, "sub"))
        for name in ["a.txt", "b b.txt", "sub/c.txt"]:
            with open(os.path.join(src, name), "w") as f:
                f.write("data " + name)

        folder: Folder = Folder(src, ChecksumType.SHA256, E_Mode.AES256CBC)
        return TableOfContent(folder, TOC_Header(self._drive(tmp), threadCount=2))

    def _drive(self, tmp: str) -> TapeDrive:
        tape_path: str = os.path.join(tmp, "faketape.bin")
        open(tape_path, "wb").close()
        td: TapeDrive = FakeTapeDrive(path=tape_path, generic_path="")
        td.tapeOverride(Tape(TapeType.of(E_TapeType.LTO_3)))
        return td

    def test_AA_headerFields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            header: dict = self._toc(tmp).header._asdict()

            self.assertEqual(header["format"], "tbkd")
            self.assertEqual(header["version"], Version.word())
            self.assertEqual(header["state"], "IDLE")
            self.assertEqual(header["thread_count"], 2)
            self.assertEqual(header["blocksize"], "128K")
            self.assertEqual(header["body_cipher"], "AES256CTR")
            self.assertEqual(header["tape"]["type"], "LTO_3")
            self.assertRegex(header["fingerprint"], r"^[0-9a-f-]{36}$")

    def test_AB_fingerprintCanBeGiven(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            self.assertEqual(TOC_Header(td, 1, fingerprint="abc").fingerprint, "abc")
            self.assertEqual(TOC_Header(td, 1, bodyCipher=E_Mode.NONE).bodyCipher, E_Mode.NONE)

    def test_B_roundTrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            toc: TableOfContent = self._toc(tmp)
            text: str = toc.seal(self.PASSPHRASE)

            keys: list = [(f.encryption_scheme.key.value, f.encryption_scheme.key.iv) for f in toc.folder.files]
            self.assertEqual(len(keys), 3)

            # nothing secret in the clear text part
            for value, iv in keys:
                self.assertNotIn(value, json.dumps(json.loads(text)["header"]))
            self.assertNotIn("a.txt", text)    # file names are in the body, too

            opened: dict = TableOfContent.open(text, self.PASSPHRASE)
            files: list = opened["body"]["folder"]["files"]
            self.assertEqual([f["path"]["rel_path"] for f in files], ["sub/c.txt", "b b.txt", "a.txt"])      # the largest first
            self.assertEqual([f["id"] for f in files], [1, 2, 3])
            restored: list = [(f["encryption"]["key"]["value"], f["encryption"]["key"]["iv"]) for f in files]
            self.assertEqual(sorted(restored), sorted(keys))

    def test_BB_firstTocHasNoChecksums(self) -> None:
        "The first TOC has the plan and the keys but no checksum values, the last one has them; the comparison accepts that"
        with tempfile.TemporaryDirectory() as tmp:
            toc: TableOfContent = self._toc(tmp)
            for f in toc.folder.files:
                f.cksum.value = "ab" * 32
            first: dict = TableOfContent.open(toc.seal(self.PASSPHRASE, checksums=False), self.PASSPHRASE)
            last: dict = TableOfContent.open(toc.seal(self.PASSPHRASE), self.PASSPHRASE)
            self.assertEqual([f["cksum"]["value"] for f in first["body"]["folder"]["files"]], ["", "", ""])
            self.assertEqual([f["cksum"]["type"] for f in first["body"]["folder"]["files"]], ["SHA256"] * 3)
            self.assertEqual([f["cksum"]["value"] for f in last["body"]["folder"]["files"]], ["ab" * 32] * 3)
            self.assertEqual(TableOfContent.differences(first, last), [])
            last["body"]["folder"]["files"][0]["cksum"]["type"] = "MD5"
            self.assertEqual(TableOfContent.differences(first, last), ["file 1: cksum.type differs"])
            first["body"]["folder"]["files"][1]["cksum"]["value"] = "cd" * 32       # a first TOC that has one must agree
            self.assertIn("file 2: cksum.value differs", TableOfContent.differences(first, last))
        print("BB_FIRST_TOC_NO_CHECKSUMS")

    def test_C_wrongPassphrase(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            toc: TableOfContent = self._toc(tmp)
            text: str = toc.seal(self.PASSPHRASE)

            with self.assertRaises(TOC_WrongPassphrase):
                TableOfContent.open(text, "wrong")
            with self.assertRaises(ValueError):
                toc.seal("")
            with self.assertRaises(ValueError):
                TableOfContent.readHeader('{"header": {"format": "tbk3"}}')

    def test_D_headerWithoutPassphraseAndTrailingState(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            toc: TableOfContent = self._toc(tmp)
            first: str = toc.seal(self.PASSPHRASE)
            self.assertEqual(TableOfContent.readHeader(first)["state"], "IDLE")

            toc.header.state = TOC_State.COMPLETE
            trailing: str = toc.seal(self.PASSPHRASE)
            self.assertEqual(TableOfContent.readHeader(trailing)["state"], "COMPLETE")
            self.assertEqual(TableOfContent.readHeader(trailing)["fingerprint"],
                             TableOfContent.readHeader(first)["fingerprint"])
            self.assertNotEqual(first, trailing)    # new salt every time

    def test_E_library(self) -> None:
        """<directory>/<fingerprint>/<stamp>.<kind>.json, the text as it is, for the owner only; no fingerprint leaves the library"""
        with tempfile.TemporaryDirectory() as tmp:
            toc: TableOfContent = self._toc(tmp)
            library: str = os.path.join(tmp, "var", "tocs")              # made when needed
            text: str = toc.seal(self.PASSPHRASE)
            path: str = TableOfContent.keep(library, text, "leading")

            self.assertEqual(os.path.dirname(path), os.path.join(library, toc.header.fingerprint))
            self.assertRegex(os.path.basename(path), r"^\d{8}_\d{6}\.leading\.json$")
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            self.assertEqual(os.listdir(os.path.dirname(path)), [os.path.basename(path)])     # no leftover
            with open(path) as f:
                self.assertEqual(f.read(), text)
            with open(path) as f:
                self.assertEqual(TableOfContent.open(f.read(), self.PASSPHRASE)["header"]["fingerprint"], toc.header.fingerprint)

            for bad in ("", "..", ".", "a/b", "../../etc", "/etc"):
                document: dict = json.loads(text)
                document["header"]["fingerprint"] = bad
                with self.assertRaisesRegex(ValueError, "cannot name a directory", msg=bad):
                    TableOfContent.keep(library, json.dumps(document), "leading")
            with self.assertRaises(ValueError):
                TableOfContent.keep(library, "no TOC", "leading")
            self.assertEqual(os.listdir(library), [toc.header.fingerprint])

    def test_EB_stopped(self) -> None:
        """
        What the library knows against a write: its leading TOC without a trailing one, or a FAILED trailing one; nothing
        for a write it does not know, a COMPLETE one, no library, a fingerprint that cannot name a directory, or the
        single TOC of a format or a cancelled write
        """
        with tempfile.TemporaryDirectory() as tmp:
            toc: TableOfContent = self._toc(tmp)
            library: str = os.path.join(tmp, "tocs")
            header: dict = TableOfContent.readHeader(toc.seal(self.PASSPHRASE))
            self.assertEqual(TableOfContent.stopped(library, header), "")                  # not written here
            TableOfContent.keep(library, toc.seal(self.PASSPHRASE, checksums=False), "leading")
            self.assertEqual(header["state"], "IDLE")
            self.assertRegex(TableOfContent.stopped(library, header), "did not end")
            for single in (TOC_State.BLANK, TOC_State.CANCELLED):           # no trailing TOC follows it
                self.assertEqual(TableOfContent.stopped(library, dict(header, state=single.name)), "", single)
            self.assertEqual(TableOfContent.stopped("", header), "")
            self.assertEqual(TableOfContent.stopped(library, dict(header, fingerprint="../x")), "")
            for state, said in ((TOC_State.FAILED, "failed"), (TOC_State.COMPLETE, "")):
                toc.header.state = state
                TableOfContent.keep(library, toc.seal(self.PASSPHRASE), "trailing")
                self.assertIn(said, TableOfContent.stopped(library, header), state)
                self.assertEqual(bool(TableOfContent.stopped(library, header)), bool(said), state)
        print("EB_STOPPED")

    def test_G_secretsStayOutOfTheJobRegistry(self) -> None:
        "The plain body (it holds the keys) and the passphrase go through openssl; neither is kept by the Job system"
        from backend.Job import Job
        with tempfile.TemporaryDirectory() as tmp:
            toc: TableOfContent = self._toc(tmp)
            key: str = toc.folder.files[0].encryption_scheme.key.value
            Job.Flush()
            text: str = toc.seal(self.PASSPHRASE)
            TableOfContent.open(text, self.PASSPHRASE)
            with self.assertRaises(TOC_WrongPassphrase):
                TableOfContent.open(text, "wrong")
            with self.assertRaises(TOC_WrongPassphrase) as why:             # openssl itself fails: its own words, not hex
                TableOfContent._openssl(E_Mode.AES256CBC, True, self.PASSPHRASE, b"@@@ not base64 @@@")
            self.assertEqual(str(why.exception), "openssl failed: error reading input file")

            self.assertEqual(len(Job.urgent), 4)                    # seal, open, wrong passphrase, broken input
            seen: str = json.dumps(Job.Registry()) + " ".join(" ".join(e.command.cmd.split()) for e in Job.urgent)
            self.assertNotIn(self.PASSPHRASE, seen)
            self.assertNotIn('"wrong"', seen)
            self.assertNotIn(key, seen)
            self.assertTrue(all(e.command.stdin is None for e in Job.urgent))
            shown: list = [e._asdict()["command"]["stdout"] for e in Job.urgent]
            self.assertTrue(shown[0])                       # the sealed TOC is no secret,
            self.assertEqual(shown[1:], [[], [], []])       # what a decryption puts out (the keys) is never shown
            Job.Flush()

    def test_F_removeEncryption(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            toc: TableOfContent = self._toc(tmp)
            toc.removeEncryption()

            self.assertEqual(toc.folder.encMode, E_Mode.NONE)
            self.assertTrue(all(f.encryption_scheme.mode is E_Mode.NONE for f in toc.folder.files))

            with self.assertRaises(ValueError):
                toc.seal(self.PASSPHRASE)           # a plain TOC has no passphrase
            text: str = toc.seal()

            document: dict = json.loads(text)
            self.assertEqual(document["header"]["body_cipher"], "NONE")
            self.assertIsInstance(document["body"], dict)       # the JSON itself, not base64
            self.assertIn("a.txt", text)

            for passphrase in ["", "ignored"]:
                opened: dict = TableOfContent.open(text, passphrase)
                files: list = opened["body"]["folder"]["files"]
                self.assertEqual(opened["body"]["folder"]["encryption_type"], "NONE")
                self.assertEqual([f["encryption"]["mode"] for f in files], ["NONE"] * 3)
                self.assertEqual([(f["encryption"]["key"]["value"], f["encryption"]["key"]["iv"]) for f in files], [("", "")] * 3)

            with self.assertRaises(RuntimeError):   # too late, the first TOC is out
                toc.removeEncryption()
        print("F_REMOVE_ENCRYPTION")


if __name__ == "__main__":
    unittest.main()
