import os
import tempfile
import unittest

# Module imports
from backend.Command import Command
from backend.Encryption import E_Mode
from backend.File import FileState
from backend.Folder import Folder
from backend.Job import EntryState, Job
from backend.Tape import Tape
from backend.TapeType import E_TapeType, TapeType
from backend.TableOfContent import TableOfContent
from backend.TapeDrive import TapeDrive
from tests.fixtures import FakeTapeDrive, blankToc
from backend.WriteJob import WriteJob


class UT_WriteJob(unittest.TestCase):

    """Scenarios and reasons: docs/tests/UT_WriteJob.md."""

    PASSPHRASE: str = "passphrase"

    def setUp(self) -> None:
        Job.Stop()
        Job.Flush()
        Job.limit = 2

    def tearDown(self) -> None:
        Job.Flush()
        Job.limit = Job.DEFAULT_THREADLIMIT

    def _drive(self, tmp: str, tape: Tape | None = None, fingerprint: str = "ut-tape") -> TapeDrive:
        "a formatted tape: the file holds its leading TOC"
        td: TapeDrive = FakeTapeDrive(os.path.join(tmp, "fake.bin"), "")
        td.tapeOverride(tape or Tape(TapeType.of(E_TapeType.LTO_8)))
        with open(td.path, "w") as f:
            f.write(blankToc(td, fingerprint))
        log: str = os.path.join(tmp, "log")
        td.rewindCommand = Command("sh -c 'echo rewind >> " + log + "'")
        td.ejectCommand = Command("sh -c 'echo eject >> " + log + "'")
        return td

    def _input(self, tmp: str) -> str:
        src: str = os.path.join(tmp, "in")
        os.makedirs(os.path.join(src, "sub"))
        for rel in ["a.bin", "b b.bin", "sub/c.bin"]:
            with open(os.path.join(src, rel), "wb") as f:
                f.write(os.urandom(5000))
        return src

    def _log(self, tmp: str) -> list:
        try:
            with open(os.path.join(tmp, "log")) as f:
                return f.read().split()
        except FileNotFoundError:
            return []

    def _tapeCommands(self, job: WriteJob) -> list:
        """What the drive was told to do, in the order of the queue."""
        out: list = []
        for e in job.entries:
            entry = Job.Get(e)
            if entry.tape:
                out.append(entry.command.cmd)
        return out

    def test_A_wholeRunList(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            tocDir: str = os.path.join(tmp, "tocs"); os.makedirs(tocDir)
            job: WriteJob = WriteJob(self._input(tmp), td, self.PASSPHRASE, tocDir=tocDir)

            self.assertEqual(job.state, "NEW")
            job.queue()
            self.assertTrue(all(Job.Get(i).drive == td.id for i in job.entries))     # also checksum, encryption, closing steps
            self.assertLessEqual(set(job.entries), set(Job.Registry(td.id)))       # next to those of the look at the leading TOC
            self.assertTrue(job.wait(60))

            self.assertEqual(job.state, "COMPLETED", str(job))
            self.assertEqual(self._log(tmp), ["rewind"] * 4)      # around the look at the leading TOC, before the first and after the last one

            # order on the tape: rewind, TOC, 3 files in tape order, TOC, rewind
            commands: list = self._tapeCommands(job)
            self.assertEqual(len(commands), 7)
            self.assertIn("echo rewind", commands[0])
            self.assertIn("bs=64K", commands[1])                              # the first TOC, its text is the input of dd
            self.assertTrue(all("openssl aes-256-cbc" in c and "| dd of=" in c for c in commands[2:5]))       # encrypt and write in one pipe
            self.assertEqual([f in c for c, f in zip(commands[2:5], ("a.bin", "b b.bin", "sub/c.bin"))], [True] * 3)    # same size: by name
            self.assertIn("bs=64K", commands[5])
            self.assertIn("echo rewind", commands[6])

            # the last TOC is what is left on the fake tape: complete, same tape as the first one, results inside
            with open(td.path) as f:
                last: dict = TableOfContent.open(f.read(), self.PASSPHRASE)
            self.assertEqual(last["header"]["state"], "COMPLETE")
            self.assertEqual(last["header"]["fingerprint"], job.toc.header.fingerprint)
            files: list = last["body"]["folder"]["files"]
            self.assertEqual([f["id"] for f in files], [1, 2, 3])
            self.assertTrue(all(len(f["cksum"]["value"]) == 64 for f in files))        # SHA256 of every file
            self.assertTrue(all(f["state"] == "IDLE" for f in files))

            copies: list = sorted(os.listdir(os.path.join(tocDir, "ut-tape")))           # the library: both TOCs
            self.assertEqual([c.split(".", 1)[1] for c in copies], ["leading.json", "trailing.json"])
            with open(os.path.join(tocDir, "ut-tape", copies[1])) as f, open(td.path) as tape:
                self.assertEqual(f.read(), tape.read())                                 # the bytes that are on the tape
            with open(os.path.join(tocDir, "ut-tape", copies[0])) as f:
                self.assertEqual(TableOfContent.open(f.read(), self.PASSPHRASE)["header"]["state"], "IDLE")
            self.assertEqual(job.messages, [])
        print(".A_WHOLE_RUN_LIST")

    def test_B_ejectOnlyOnRequest(self) -> None:
        for eject in [False, True]:
            with tempfile.TemporaryDirectory() as tmp:
                td: TapeDrive = self._drive(tmp)
                job: WriteJob = WriteJob(self._input(tmp), td, self.PASSPHRASE, eject=eject)
                job.queue()
                self.assertTrue(job.wait(60))
                self.assertEqual(job.state, "COMPLETED")
                self.assertEqual(self._log(tmp), ["rewind"] * 4 + (["eject"] if eject else []))
            Job.Flush()
        print("B_EJECT_ON_REQUEST")

    def test_C_failedFileAbortsButClosesTheTape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            Job.limit = 1
            job: WriteJob = WriteJob(self._input(tmp), td, self.PASSPHRASE, eject=True)
            job.queue()
            write2 = [e for phase, e in job.folder.files[1].entries if phase is FileState.WRITE][0]
            write2.prepare = lambda: os.remove(job.folder.files[1].path.path)     # the file vanishes after its checksum, before the drive takes it
            self.assertTrue(job.wait(60))

            self.assertEqual(job.state, "FAILED")
            self.assertEqual([f.state for f in job.folder.files], [FileState.IDLE, FileState.ERROR, FileState.ERROR])
            self.assertEqual(self._log(tmp), ["rewind"] * 4)      # closed anyway, and NOT ejected

            with open(td.path) as f:                                    # the last TOC was still written
                self.assertEqual(TableOfContent.open(f.read(), self.PASSPHRASE)["header"]["state"], "FAILED")
        print("C_FAILED_CLOSES_THE_TAPE")

    def test_D_refusedUpFront(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src: str = self._input(tmp)

            empty: str = os.path.join(tmp, "empty"); os.makedirs(empty)
            with self.assertRaises(ValueError):
                WriteJob(empty, self._drive(tmp), self.PASSPHRASE).queue()

            with self.assertRaises(ValueError):                         # write protected
                WriteJob(src, self._drive(tmp, Tape(TapeType.of(E_TapeType.LTO_8), write_protect=True)), self.PASSPHRASE).queue()

            with self.assertRaises(ValueError):                         # no tape
                WriteJob(src, self._drive(tmp, Tape()), self.PASSPHRASE).queue()

            big: str = os.path.join(tmp, "big"); os.makedirs(big)
            with open(os.path.join(big, "huge.bin"), "wb") as f:
                f.truncate(200 * 10**9)                                 # sparse, LTO-1 holds 100 GB
            with self.assertRaises(ValueError):
                WriteJob(big, self._drive(tmp, Tape(TapeType.of(E_TapeType.LTO_1))), self.PASSPHRASE).queue()

            job: WriteJob = WriteJob(src, self._drive(tmp), self.PASSPHRASE)
            job.queue()
            with self.assertRaises(RuntimeError):                       # only once
                job.queue()
            job.wait(60)
            self.assertEqual(self._log(tmp), ["rewind"] * 4)            # the refused ones did nothing to the tape: only the one run
        print("D_REFUSED_UP_FRONT")

    def test_E_firstTocWaitsForNoChecksum(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            job: WriteJob = WriteJob(self._input(tmp), td, self.PASSPHRASE)
            first: list = []
            original = job._firstToc
            job._firstToc = lambda: (original(), first.append(job.toc.sealed))      # what goes on the tape first
            job.queue()

            tape: list = [Job.Get(e) for e in job.entries if Job.Get(e).tape]
            checksums: list = [e.id for f in job.folder.files for phase, e in f.entries if phase is FileState.CKSUM_CALC]
            self.assertEqual(len(checksums), 3)
            self.assertEqual((tape[0].state.name, tape[0].parents), ("READY4EXEC", []))     # the drive starts at once: rewind
            self.assertEqual(tape[1].parents, [])                                           # the first TOC waits for no checksum (the drive keeps the order)
            self.assertEqual(tape[2].parents, [checksums[0]])                               # the first file: its own checksum, nobody else's

            self.assertTrue(job.wait(60))
            self.assertEqual(job.state, "COMPLETED", str(job))

            a: dict = TableOfContent.open(first[0], self.PASSPHRASE)
            b: dict = TableOfContent.open(job.toc.sealed, self.PASSPHRASE)
            self.assertEqual(a["header"]["state"], "IDLE")
            self.assertEqual(b["header"]["state"], "COMPLETE")
            self.assertEqual(TableOfContent.differences(a, b), [])                  # the same plan and keys
            self.assertEqual([f["cksum"]["value"] for f in a["body"]["folder"]["files"]], ["", "", ""])     # the checksums are in the last one
            self.assertTrue(all(len(f["cksum"]["value"]) == 64 for f in b["body"]["folder"]["files"]))
            sizes: list = [f["size"] for f in b["body"]["folder"]["files"]]
            self.assertEqual(sizes, sorted(sizes, reverse=True))                    # the largest file first
        print("E_FIRST_TOC_NO_CHECKSUMS")

    def test_F_unreadableFileFailsTheTape(self) -> None:
        "A file that cannot be read: the job fails, nothing is written behind it. Whether the first TOC and the first file were on the tape by then is a race"
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            tocDir: str = os.path.join(tmp, "tocs"); os.makedirs(tocDir)
            with open(td.path) as f:
                before: str = f.read()
            job: WriteJob = WriteJob(self._input(tmp), td, self.PASSPHRASE, tocDir=tocDir, eject=True)
            os.remove(job.folder.files[1].path.path)        # the second file vanishes before its checksum
            job.queue()
            self.assertTrue(job.wait(60))

            self.assertEqual(job.state, "FAILED")
            with open(td.path) as f:
                text: str = f.read()
            if text != before:              # the first TOC went to the tape: the last TOC says what became of it
                self.assertEqual(TableOfContent.open(text, self.PASSPHRASE)["header"]["state"], "FAILED")
            self.assertIn(self._log(tmp), (["rewind"] * 3, ["rewind"] * 4))      # the closing rewind, no eject
            if os.path.isdir(os.path.join(tocDir, "ut-tape")):                         # a copy only of what went to the tape
                self.assertEqual(len(os.listdir(os.path.join(tocDir, "ut-tape"))), 0 if text == before else 2)
            done: list = [Job.Get(e) for e in job.entries if Job.Get(e).tape and ".crypt" in Job.Get(e).command.cmd and Job.Get(e).command.didRun]
            self.assertLessEqual(len(done), 1)                                          # none behind the failed one
        print("F_FAILED_TAPE")

    def test_G_passphraseRules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src: str = self._input(tmp)
            td: TapeDrive = self._drive(tmp)

            with self.assertRaisesRegex(ValueError, "Passphrase for encryption required"):
                WriteJob(src, td, "")
            with self.assertRaises(ValueError):                                     # both at once
                WriteJob(src, td, self.PASSPHRASE, unencrypted=True)
            with self.assertRaises(ValueError):                                     # NONE is what unencrypted is for
                WriteJob(src, td, self.PASSPHRASE, encryption=E_Mode.NONE)
            WriteJob(src, td, "", unencrypted=True)                     # fine
        print("G_PASSPHRASE_RULES")

    def test_H_unencrypted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            src: str = self._input(tmp)
            job: WriteJob = WriteJob(src, td, "", unencrypted=True)
            job.queue()
            self.assertTrue(job.wait(60))
            self.assertEqual(job.state, "COMPLETED", str(job))
            self.assertEqual(job._asdict()["encryption"], "NONE")                    # what the TOC says, not the mode asked for

            commands: list = self._tapeCommands(job)
            self.assertEqual(len(commands), 7)
            self.assertTrue(all(".crypt" not in c for c in commands))               # the originals go to the tape
            self.assertIn(os.path.join(src, "a.bin"), commands[2])

            with open(td.path) as f:
                text: str = f.read()
            last: dict = TableOfContent.open(text)                                  # no passphrase
            self.assertEqual(last["header"]["body_cipher"], "NONE")
            self.assertEqual(last["header"]["state"], "COMPLETE")
            files: list = last["body"]["folder"]["files"]
            self.assertEqual([f["encryption"]["mode"] for f in files], ["NONE"] * 3)
            self.assertTrue(all(f["encryption"]["key"]["value"] == "" for f in files))
            self.assertEqual(os.listdir(src).count("a.bin"), 1)                     # nothing was added next to the originals
            self.assertFalse(any(n.endswith(".crypt") for n in os.listdir(src)))
        print("H_UNENCRYPTED")


    def test_I_noEncryptedCopy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src: str = os.path.join(tmp, "in")
            os.makedirs(src)
            for n in range(12):
                with open(os.path.join(src, "f%02d.bin" % n), "wb") as f:
                    f.write(os.urandom(200000))
            before: set = set(os.listdir(tmp))
            job: WriteJob = WriteJob(src, self._drive(tmp), self.PASSPHRASE)
            job.queue()

            seen: set = set()
            while not job.wait(0.005):
                seen |= set(os.listdir(tmp))

            self.assertEqual(job.state, "COMPLETED", str(job))
            self.assertEqual(sorted(os.listdir(src)), ["f%02d.bin" % n for n in range(12)])    # nothing next to the originals
            self.assertEqual(seen - before - {"log", "fake.bin"}, set())                       # and nothing anywhere else
        print("I_NO_ENCRYPTED_COPY")

    def test_J_fingerprintFromTheLeadingToc(self) -> None:
        "the fingerprint of the tape is the one of its leading TOC; without a cleanly read one nothing is written"
        with tempfile.TemporaryDirectory() as tmp:
            src: str = self._input(tmp)
            td: TapeDrive = self._drive(tmp, fingerprint="toc-fingerprint")
            job: WriteJob = WriteJob(src, td, self.PASSPHRASE)
            self.assertEqual(job.toc.header.fingerprint, "")
            job.queue()
            self.assertEqual(job.toc.header.fingerprint, "toc-fingerprint")
            self.assertTrue(job.wait(60))
            with open(td.path) as f:
                self.assertEqual(TableOfContent.readHeader(f.read())["fingerprint"], "toc-fingerprint")

            looked: WriteJob = WriteJob(src, td, self.PASSPHRASE)
            rewinds: int = len(self._log(tmp))
            looked.queue("seen-before")                         # from a look that is done: the tape is not read first
            self.assertEqual((looked.toc.header.fingerprint, looked._asdict()["source"]), ("seen-before", src))
            self.assertEqual((looked._asdict()["encryption"], looked._asdict()["checksum"]), ("AES256CBC", "SHA256"))
            self.assertTrue(looked.wait(60))
            self.assertEqual(len(self._log(tmp)) - rewinds, 2)  # its own rewinds, none of a look
            with open(td.path) as f:
                self.assertEqual(TableOfContent.readHeader(f.read())["fingerprint"], "seen-before")

            for content in ("", "what was on the tape", '{"header": {"format": "tbkd"}}'):
                with open(td.path, "w") as f:
                    f.write(content)
                refused: WriteJob = WriteJob(src, td, self.PASSPHRASE)
                with self.assertRaisesRegex(ValueError, "Change the tape, or format it", msg=repr(content)):
                    refused.queue()
                self.assertEqual((refused.state, refused.entries), ("NEW", []))
                with open(td.path) as f:
                    self.assertEqual(f.read(), content)
        print("J_FINGERPRINT_FROM_THE_LEADING_TOC")


    def test_K_noCopyIsNoFailure(self) -> None:
        "a library that cannot be written costs only the copies: both TOCs go to the tape, the job is good and says what is missing"
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            library: str = os.path.join(tmp, "a file, no directory")
            open(library, "w").close()
            job: WriteJob = WriteJob(self._input(tmp), td, self.PASSPHRASE, tocDir=library)
            job.queue()
            self.assertTrue(job.wait(60))
            self.assertEqual(job.state, "COMPLETED", str(job))
            with open(td.path) as f:
                self.assertEqual(TableOfContent.open(f.read(), self.PASSPHRASE)["header"]["state"], "COMPLETE")
            self.assertEqual([m.split(" TOC")[0] for m in job.messages], ["The leading", "The trailing"])
        print("K_NO_COPY")

    def test_L_noCopyOfWhatIsNotOnTheTape(self) -> None:
        "the write of the first TOC fails: nothing gets into the library"
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            library: str = os.path.join(tmp, "tocs")
            job: WriteJob = WriteJob(self._input(tmp), td, self.PASSPHRASE, tocDir=library)
            job.queue()
            os.remove(td.path)                      # after the look at the leading TOC. `dd conv=nocreat`: no drive, no write
            self.assertTrue(job.wait(60))
            self.assertEqual(job.state, "FAILED")
            self.assertFalse(os.path.exists(library))
        print("L_NOT_ON_TAPE")

    def test_M_everyFileIsInTheTOC(self) -> None:
        "what a walk of its own finds below the source is in the TOC that is on the tape, each once, with its size; nothing else"
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            src: str = os.path.join(tmp, "in")
            names: list = ["a", "a ", " b", "tab\t", "cr\rx", "back\\slash", "it's", '"quoted"', "$HOME", "*", "-rf", "ümlaut ß",
                           ".hidden", ".dir/.x", "d/e/f/g/deep", "d/a", "empty"]
            for n, name in enumerate(names):
                path: str = os.path.join(src, name)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as f:
                    f.write(b"" if name == "empty" else os.urandom(100 + n))

            job: WriteJob = WriteJob(src, td, self.PASSPHRASE)
            job.queue()
            self.assertTrue(job.wait(120))
            self.assertEqual(job.state, "COMPLETED", str(job))

            there: list = sorted((os.path.relpath(os.path.join(base, n), src), os.path.getsize(os.path.join(base, n)))
                                 for base, _, files in os.walk(src) for n in files)
            self.assertEqual(len(there), len(names))                        # the walk sees all of them
            with open(td.path) as f:
                toc: dict = TableOfContent.open(f.read(), self.PASSPHRASE)
            listed: list = sorted((e["path"]["rel_path"], e["size"]) for e in toc["body"]["folder"]["files"])
            self.assertEqual(listed, there)
        print("M_EVERY_FILE_IN_THE_TOC")

    def test_N_keptAfterTheRegistryForgot(self) -> None:
        """the next job of the tape recycles the finished entries: the job and its files still know how they ended"""
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            Job.limit = 1
            job: WriteJob = WriteJob(self._input(tmp), td, self.PASSPHRASE)
            job.queue()
            write2 = [e for phase, e in job.folder.files[1].entries if phase is FileState.WRITE][0]
            write2.prepare = lambda: os.remove(job.folder.files[1].path.path)
            self.assertTrue(job.wait(60))

            Job.NewList(job.toc.header.fingerprint)
            self.assertFalse(set(job.entries) & set(Job.Registry(td.id)))
            self.assertEqual(job.state, "FAILED")
            self.assertEqual([f.state for f in job.folder.files], [FileState.IDLE, FileState.ERROR, FileState.ERROR])
            self.assertEqual(job._asdict()["state"], "FAILED")
            steps: list = job._asdict()["steps"]                       # the steps too, each with its parent
            self.assertEqual([s["id"] for s in steps], job.entries)
            byId: dict = {s["id"]: s for s in steps}
            self.assertEqual((byId[job.firstToc]["action"], byId[job.firstToc]["affects"]), ("WRITE", "first TOC"))
            write1: dict = byId[[e for phase, e in job.folder.files[0].entries if phase is FileState.WRITE][0].id]
            parent: dict = byId[write1["depends_on"]]                  # its checksum, done before
            self.assertEqual((write1["state"], parent["state"], parent["command"]["progress"]), ("COMPLETED", "COMPLETED", 1.0))
            self.assertTrue(all(p in byId for s in steps for p in ([s["depends_on"]] if s["depends_on"] else []) + s["wait_for"]))
        print("N_KEPT_AFTER_THE_REGISTRY_FORGOT")

    def _stoppedInTheFirstFile(self, tmp: str, td: TapeDrive, abort: bool) -> WriteJob:
        "A write that a request ends while the first file goes to the tape (a write that does not end by itself)"
        tocDir: str = os.path.join(tmp, "tocs")
        job: WriteJob = WriteJob(self._input(tmp), td, self.PASSPHRASE, tocDir=tocDir, eject=True)
        job.queue()
        write1 = [e for phase, e in job.folder.files[0].entries if phase is FileState.WRITE][0]
        write1.command.cmd = "sleep 30 | cat"
        while write1.state is not EntryState.RUNNING:
            Job.Refresh()
        job.cancel(abort=abort)
        self.assertTrue(job.wait(60))
        self.assertEqual(Job.Run(Command("pgrep -x -f 'sleep 30'")).stdout, [])
        return job

    def test_O_cancel(self) -> None:
        """
        A cancel ends the write and hides what was written: rewind, a CANCELLED TOC without files at the begin of the
        tape, rewind; no trailing TOC, no eject. Before the tape was written it leaves the tape as it was.
        """
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            job: WriteJob = self._stoppedInTheFirstFile(tmp, td, abort=False)
            self.assertEqual((job.state, job._asdict()["messages"]), ("CANCELLED", [WriteJob.ENDED["CANCELLED"]]))
            with open(td.path) as f:                                    # what the fake tape holds last: the CANCELLED TOC
                hidden: dict = TableOfContent.open(f.read())
            self.assertEqual((hidden["header"]["state"], hidden["header"]["fingerprint"]), ("CANCELLED", "ut-tape"))
            self.assertEqual(hidden["body"]["folder"]["files"], [])
            self.assertEqual(self._log(tmp), ["rewind"] * 5)            # the look, before the first TOC, around the FAILED one
            self.assertEqual([(s["action"], s["affects"]) for s in job._asdict()["steps"][-3:]],
                             [("REWIND", td.id), ("WRITE", "first TOC"), ("REWIND", td.id)])
            kept: list = sorted(n.split(".", 1)[1] for n in os.listdir(os.path.join(tmp, "tocs", "ut-tape")))
            self.assertEqual(kept, ["cancelled.json", "leading.json"])
            with self.assertRaisesRegex(ValueError, "not running"):
                job.cancel()

        with tempfile.TemporaryDirectory() as tmp:
            td = self._drive(tmp)
            job = WriteJob(self._input(tmp), td, self.PASSPHRASE)
            job.queue()
            job.cancel()                                                # nothing has started
            self.assertTrue(job.wait(60))
            self.assertEqual((job.state, job._asdict()["messages"]), ("CANCELLED", [WriteJob.ENDED["UNTOUCHED"]]))
            with open(td.path) as f:
                self.assertEqual(TableOfContent.readHeader(f.read())["state"], "BLANK")
            self.assertEqual(self._log(tmp), ["rewind"] * 2)            # the look only
        print("O_CANCEL")

    def test_P_abort(self) -> None:
        "An abort ends the write and nothing else: no trailing TOC, no rewind, the tape is not valid. It also ends a cancel."
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            job: WriteJob = self._stoppedInTheFirstFile(tmp, td, abort=True)
            self.assertEqual((job.state, job._asdict()["messages"]), ("ABORTED", [WriteJob.ENDED["ABORTED"]]))
            with open(td.path) as f:                                    # the leading TOC, and nothing behind it
                self.assertEqual(TableOfContent.readHeader(f.read())["state"], "IDLE")
            self.assertEqual(self._log(tmp), ["rewind"] * 3)            # the look, before the first TOC

        with tempfile.TemporaryDirectory() as tmp:
            td = self._drive(tmp)
            job = WriteJob(self._input(tmp), td, self.PASSPHRASE)
            job.queue("ut-tape")
            first = Job.Get(job.firstToc)
            while first.state is not EntryState.COMPLETED:
                Job.Refresh()
            td.rewindCommand = Command("sleep 30")                      # the rewind of the cancel does not end by itself
            job.cancel()
            self.assertEqual(job.state, "RUNNING")
            Job.Refresh()
            job.cancel(abort=True)
            self.assertTrue(job.wait(60))
            self.assertEqual((job.state, job._asdict()["messages"]), ("ABORTED", [WriteJob.ENDED["ABORTED"]]))
            self.assertEqual(Job.Run(Command("pgrep -x -f 'sleep 30'")).stdout, [])
        print("P_ABORT")

    def test_Q_swappedTape(self) -> None:
        """
        A write after a look reads the leading TOC again before it writes: on another tape (swapped since the look) it
        writes nothing and says so; on the same one it writes
        """
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            with open(td.path) as f:
                seen: dict = TableOfContent.readHeader(f.read())               # what the look read
            with open(td.path, "w") as f:
                f.write(blankToc(td, "another-tape"))                           # swapped since
            with open(td.path) as f:
                other: str = f.read()
            job: WriteJob = WriteJob(self._input(tmp), td, self.PASSPHRASE)
            job.queue("ut-tape", seen=seen)
            self.assertTrue(job.wait(60))
            self.assertEqual(job.state, "REFUSED")
            self.assertEqual(len(job._asdict()["messages"]), 1)
            self.assertRegex(job._asdict()["messages"][0], r"^The tape in the drive is not the one the look read \(its leading TOC is "
                             r"another-tape of .+\): nothing was written, the heartbeat looks at the tape again$")
            self.assertTrue(td._gather)                                         # the drive is asked again once it is idle
            self.assertFalse(any(e.state is EntryState.FAILED and e.command.didRun for e in job._steps))    # nothing that ran failed
            with open(td.path) as f:
                self.assertEqual(f.read(), other)                               # untouched
            self.assertEqual(self._log(tmp), ["rewind"] * 3)                    # before and after the read, and the closing one

        with tempfile.TemporaryDirectory() as tmp:
            td = self._drive(tmp)
            with open(td.path) as f:
                seen = TableOfContent.readHeader(f.read())
            job = WriteJob(self._input(tmp), td, self.PASSPHRASE)
            job.queue("ut-tape", seen=seen)
            self.assertTrue(job.wait(60))
            self.assertEqual(job.state, "COMPLETED", str(job))
        print("Q_SWAPPED_TAPE")

if __name__ == "__main__":
    unittest.main()
