import copy
import json
import os
import shutil
import tempfile
import unittest
import unittest.mock

# Module imports
from backend.Checksum import ChecksumType
from backend.Encryption import E_Mode, Key
from backend.Fingerprint import Fingerprint
from backend.File import File, FileState
from backend.Folder import Folder
from backend.Job import EntryState, Job, JobBusy
from backend.ReadJob import ReadJob
from backend.TD_Pool import TD_Pool
from backend.TableOfContent import TableOfContent, TOC_Header, TOC_WrongPassphrase
from backend.Command import Command
from backend.Tape import Tape
from backend.TapeType import E_TapeType, TapeType
from backend.TapeDrive import TapeDrive, TD_State
from tests.fixtures import FakeTapeDrive, blankToc
from backend.WriteJob import WriteJob


class FakeTape(FakeTapeDrive):

    """
    A tape as a directory: every tape file is a file `<n>`, in the order it was queued since the last rewind. The
    real drive does the same, because it works strictly in the order of the queue. A read of what is not there fails.
    """

    def __init__(self, directory: str) -> None:
        super().__init__(os.path.join(directory, "x"), "", wwid="fake")     # one id for all paths
        self.tapeOverride(Tape(TapeType.of(E_TapeType.LTO_8)))
        self.rewindCommand = Command("true")
        self.directory: str = directory
        self.position: int = 0
        self.reads: list = []       # every tape file that was read, in order

    def _next(self) -> str:
        self.position += 1
        return os.path.join(self.directory, str(self.position - 1))

    def Rewind(self, *a, **k) -> str:
        self.position = 0
        return super().Rewind(*a, **k)

    def Write(self, source: str = "", *a, **k) -> str:
        self.path = self._next()
        open(self.path, "ab").close()       # a device is there, dd never creates it
        return super().Write(source, *a, **k)

    def Read(self, target: str = "", *a, **k) -> str:
        self.path = self._next()
        self.reads.append(os.path.basename(self.path))
        return super().Read(target, *a, **k)


class UT_ReadJob(unittest.TestCase):

    """
    The restore side. E and F use the real drive and OVERWRITE the tape in the first drive from its begin,
    only with TBKD_TEST_TAPE=1. Scenarios and reasons: docs/tests/UT_ReadJob.md.
    """

    MOUNT: str = os.environ.get("TBKD_TEST_MOUNT", "/dev/shm")      # where the test files go
    PASSPHRASE: str = "passphrase"

    def setUp(self) -> None:
        Job.Stop()
        Job.Flush()
        Job.limit = 2

    def tearDown(self) -> None:
        Job.Flush()
        Job.limit = Job.DEFAULT_THREADLIMIT

    def _input(self, tmp: str) -> str:
        src: str = os.path.join(tmp, "in")
        os.makedirs(os.path.join(src, "sub"))
        for rel, size in [("a.bin", 5000), ("b b.bin", 300000), ("sub/c.bin", 0), ("sub/d.bin", 70000)]:
            with open(os.path.join(src, rel), "wb") as f:
                f.write(os.urandom(size))
        return src

    def _tocs(self, tmp: str) -> tuple:
        """First and last TOC as TableOfContent.open() returns them, and the folder."""
        folder: Folder = Folder(self._input(tmp), ChecksumType.SHA256, E_Mode.AES256CBC)
        toc: TableOfContent = TableOfContent(folder, TOC_Header(self._fakeDrive(), 2))
        for f in folder.files:                      # the write job knows every checksum before the first TOC
            f.cksum.create()
            Job.Run(f.cksum.cmd, 60000)
            f.cksum._status()
        first: dict = {"header": toc.header._asdict(), "body": {"folder": folder._asdict()}}
        last: dict = {"header": copy.deepcopy(first["header"]), "body": {"folder": folder._asdict()}}
        last["header"]["state"] = "COMPLETE"
        return first, last, folder

    def _fakeDrive(self):
        from backend.Tape import Tape
        from backend.TapeDrive import TapeDrive
        td: TapeDrive = FakeTapeDrive("/dev/null", "")
        td.tapeOverride(Tape(TapeType.of(E_TapeType.LTO_8)))
        return td

    def test_A_keyFromTheToc(self) -> None:
        key: Key = Key()
        again: Key = Key(key.length, key.value, key.iv)
        self.assertEqual((again.value, again.iv, again.length), (key.value, key.iv, key.length))
        with self.assertRaises(ValueError):
            Key(key.length, key.value[:-2], key.iv)
        for iv in ["", "00", "$(touch /tmp/x)", "0" * 31 + ";", "0" * 32 + "\n", None]:
            with self.assertRaises(ValueError, msg=repr(iv)):
                Key(key.length, key.value, iv)
        with self.assertRaises(ValueError):
            Key(key.length, "x" * 64, key.iv)
        print(".A_KEY_FROM_TOC")

    def test_AB_keyIsNoCommand(self) -> None:
        """The key of a prepared tape must not run anything, and nothing is created in the target"""
        with tempfile.TemporaryDirectory() as tmp:
            marker: str = os.path.join(tmp, "marker")
            target: str = os.path.join(tmp, "out")
            entry: dict = {"id": 1, "size": 4, "path": {"rel_path": "x"}, "cksum": {"type": "NONE", "value": ""},
                           "encryption": {"mode": "AES256CBC", "key": {"length": "medium", "value": "0" * 64, "iv": "$(touch " + marker + ")"}}}
            with self.assertRaises(ValueError):
                File.Restore(entry, target)
            self.assertFalse(os.path.exists(marker) or os.path.exists(target))
        print("AB_KEY_IS_NO_COMMAND")

    def test_B_restoreFromEntry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            first, last, folder = self._tocs(tmp)
            target: str = os.path.join(tmp, "out")
            os.makedirs(os.path.join(tmp, "tape"))
            td: FakeTape = FakeTape(os.path.join(tmp, "tape"))

            self.assertTrue(Job.Wait([f.Write(td) for f in folder.files], 30))      # onto the tape as the write job does, encrypted on the way
            entries: list = last["body"]["folder"]["files"]

            restored: list = [File.Restore(e, target) for e in entries]
            self.assertTrue(Job.Wait([td.Rewind()], 30))
            ids: list = []
            for f, original in zip(restored, folder.files):
                self.assertEqual(f.size, original.size)
                ids.append(f.Validate(dependsOn=f.Read(td, f.path.path)))           # tape and decrypt in one pipe, then the checksum of the TOC
            self.assertTrue(Job.Wait(ids, 60))

            for f, original in zip(restored, folder.files):
                self.assertEqual(f.state, FileState.IDLE, str(f))
                with open(f.path.path, "rb") as a, open(original.path.path, "rb") as b:
                    self.assertEqual(a.read(), b.read())
            self.assertTrue(os.path.isdir(os.path.join(target, "sub")))

            # one wrong checksum in the TOC
            entry: dict = copy.deepcopy(entries[0])
            entry["cksum"]["value"] = "0" * 64
            bad: File = File.Restore(entry, os.path.join(tmp, "out2"))
            self.assertTrue(Job.Wait([td.Rewind()], 30))
            self.assertTrue(Job.Wait([bad.Validate(dependsOn=bad.Read(td, bad.path.path))], 60))
            self.assertEqual(bad.state, FileState.MISMATCH)
        print("B_RESTORE_FROM_ENTRY")

    def test_BB_restorePlainEntry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            first, last, folder = self._tocs(tmp)
            entry: dict = copy.deepcopy(last["body"]["folder"]["files"][0])
            entry["encryption"] = {"mode": "NONE", "key": {"length": "medium", "value": "", "iv": ""}}

            f: File = File.Restore(entry, os.path.join(tmp, "out"))      # an empty value must not become a random key
            self.assertEqual((f.encryption_scheme.mode, f.encryption_scheme.key.value, f.encryption_scheme.key.iv), (E_Mode.NONE, "", ""))
            self.assertEqual(f.encryption_scheme.filter(), "")               # nothing to do
        print("BB_RESTORE_PLAIN_ENTRY")

    def test_C_differences(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            first, last, _ = self._tocs(tmp)
            self.assertEqual(TableOfContent.differences(first, last), [])       # only the state is a result

            other: dict = copy.deepcopy(last)
            other["header"]["fingerprint"] = "another"
            other["body"]["folder"]["files"][1]["encryption"]["key"]["iv"] = "00"
            other["body"]["folder"]["files"][2]["size"] = 1
            other["body"]["folder"]["files"][3]["cksum"]["value"] = "ff"        # both TOCs hold the checksums
            found: str = " ".join(TableOfContent.differences(first, other))
            for expected in ["header.fingerprint", "file 2: iv", "file 3: size", "file 4: cksum.value"]:
                self.assertIn(expected, found)
            for f in last["body"]["folder"]["files"]:                           # no key material in the report
                self.assertNotIn(f["encryption"]["key"]["value"], found)
                self.assertNotIn(f["encryption"]["key"]["iv"], found)

            short: dict = copy.deepcopy(last)
            short["body"]["folder"]["files"].pop()
            self.assertIn("files", TableOfContent.differences(first, short)[0])
        print("C_DIFFERENCES")

    def test_D_staysInTheTarget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, last, _ = self._tocs(tmp)
            entry: dict = copy.deepcopy(last["body"]["folder"]["files"][0])
            entry["path"]["rel_path"] = "../escaped.bin"
            with self.assertRaises(ValueError):
                File.Restore(entry, os.path.join(tmp, "out"))
            self.assertFalse(os.path.exists(os.path.join(tmp, "escaped.bin")))
        print("D_STAYS_IN_TARGET")

    # === FAKE TAPE ===========================================================

    def test_DG_emptyPlainFile(self) -> None:
        with tempfile.TemporaryDirectory(dir=self.MOUNT if os.path.ismount(self.MOUNT) else None) as tmp:
            td, write = self._written(tmp, unencrypted=True)                # sub/c.bin is empty
            self.assertEqual(sorted(os.listdir(td.directory)), [str(n) for n in range(5)])      # TOC, 3 files, TOC
            job: ReadJob = self._restore(td, tmp, "")
            self.assertEqual(job.state, "COMPLETED", str(job))
            self.assertEqual(td.reads, ["0", "0", "1", "2", "3", "4"])
            for f in write.folder.files:
                with open(f.path.path, "rb") as a, open(os.path.join(tmp, "out", f.path.relPath), "rb") as b:
                    self.assertEqual(a.read(), b.read(), f.path.relPath)
        print("DG_EMPTY_PLAIN_FILE")

    def test_DH_checksumsComeFromTheLastToc(self) -> None:
        "The first TOC has no checksum values: they are compared after the last TOC was read. A wrong one is a MISMATCH, a missing one a refused tape"
        def spoil(td, change) -> None:
            self._toc(td, 4, change=change)
        for name, change, mismatch in (("wrong value", lambda t: t["body"]["folder"]["files"][0]["cksum"].update(value="00" * 32), True),
                                       ("no value", lambda t: t["body"]["folder"]["files"][0]["cksum"].update(value=""), False)):
            with tempfile.TemporaryDirectory(dir=self.MOUNT if os.path.ismount(self.MOUNT) else None) as tmp:
                td, write = self._written(tmp, unencrypted=True)
                first: dict = json.load(open(os.path.join(td.directory, "0")))
                self.assertEqual({f["cksum"]["value"] for f in first["body"]["folder"]["files"]}, {""}, name)    # nothing in the first TOC
                spoil(td, change)
                job: ReadJob = self._restore(td, tmp, "")
                self.assertEqual(job.state, "FAILED", name)
                states: list = [f["state"] for f in job._asdict()["files"]]
                if mismatch:
                    self.assertEqual(states[0], "MISMATCH", name)           # the file is there, but it is not what was written
                    self.assertEqual(states[1:], ["IDLE"] * (len(states) - 1), name)
                else:
                    self.assertIn("no checksum for", " ".join(job._asdict()["messages"]), name)
        print("DH_CHECKSUMS_FROM_THE_LAST_TOC")

    def _written(self, tmp: str, unencrypted: bool = False) -> tuple:
        os.makedirs(os.path.join(tmp, "tape"))
        td: FakeTape = FakeTape(os.path.join(tmp, "tape"))
        with open(os.path.join(td.directory, "0"), "w") as f:       # a formatted tape
            f.write(blankToc(td))
        write: WriteJob = WriteJob(self._input(tmp), td, "" if unencrypted else self.PASSPHRASE, unencrypted=unencrypted)
        write.queue()
        self.assertTrue(write.wait(120))
        self.assertEqual(write.state, "COMPLETED", str(write))
        if not unencrypted:
            self.assertEqual(sorted(os.listdir(td.directory)), [str(n) for n in range(6)])  # TOC, 4 files, TOC
        td.reads = []
        return td, write

    def _restore(self, td: FakeTape, tmp: str, passphrase: str = PASSPHRASE) -> ReadJob:
        job: ReadJob = ReadJob(td, os.path.join(tmp, "out"), tocDir=os.path.join(tmp, "tocs"))
        os.makedirs(job.tocDir, exist_ok=True)
        job.open()
        job.queue(passphrase)
        self.assertTrue(job.wait(120))
        self.assertEqual(job._passphrase, "")
        return job

    def _toc(self, td: FakeTape, n: int, state: str = "", change=None) -> None:
        """Changes the TOC in tape file n."""
        import json
        path: str = os.path.join(td.directory, str(n))
        with open(path) as f:
            toc: dict = json.load(f)
        if state:
            toc["header"]["state"] = state
        if change:
            change(toc)
        with open(path, "w") as f:
            json.dump(toc, f)

    def test_DA_wholeWay(self) -> None:
        with tempfile.TemporaryDirectory(dir=self.MOUNT if os.path.ismount(self.MOUNT) else None) as tmp:
            td, write = self._written(tmp)
            job: ReadJob = self._restore(td, tmp)
            self.assertEqual(job.state, "COMPLETED", str(job))
            self.assertEqual(job.messages, [])
            for f in write.folder.files:
                with open(f.path.path, "rb") as a, open(os.path.join(tmp, "out", f.path.relPath), "rb") as b:
                    self.assertEqual(a.read(), b.read(), f.path.relPath)
            self.assertEqual(td.reads, ["0", "0", "1", "2", "3", "4", "5"])     # nothing skipped, nothing behind the last TOC
            for f in job.files:     # the checksum was made while the tape was read, the compare reads nothing
                self.assertEqual([e.command.cmd for p, e in f.entries if p is FileState.VALIDATING], ["true"], f.path.relPath)
            kept: str = os.path.join(job.tocDir, write.toc.header.fingerprint)
            self.assertEqual(sorted(n.split(".", 1)[1] for n in os.listdir(kept)), ["leading.plain.json", "trailing.plain.json"])
            steps: list = job._asdict()["steps"]           # those of the restore, no longer the look
            self.assertEqual([s["id"] for s in steps], job.entries)
            self.assertEqual({s["runlist"] for s in steps}, {job.runlist})
        print("DA_WHOLE_WAY")

    def test_DG_noCopyIsNoFailure(self) -> None:
        "a library that cannot be written costs only the copies: the restore is good and says what is missing"
        with tempfile.TemporaryDirectory(dir=self.MOUNT if os.path.ismount(self.MOUNT) else None) as tmp:
            td, _ = self._written(tmp)
            library: str = os.path.join(tmp, "a file")
            open(library, "w").close()
            job: ReadJob = ReadJob(td, os.path.join(tmp, "out"), tocDir=library)
            job.open()
            job.queue(self.PASSPHRASE)
            self.assertTrue(job.wait(120))
            self.assertEqual(job.state, "COMPLETED", str(job))
            self.assertEqual([m.split(":")[0] for m in job.messages], ["The TOCs are not in the library"])
        print("DG_NO_COPY")

    def _refused(self, name: str, spoil) -> ReadJob:
        with tempfile.TemporaryDirectory(dir=self.MOUNT if os.path.ismount(self.MOUNT) else None) as tmp:
            td, _ = self._written(tmp)
            spoil(td)
            job: ReadJob = self._restore(td, tmp)
            self.assertEqual(job.state, "FAILED", name)
            self.assertIn("must not be trusted", str(job))
            self.assertEqual(os.listdir(job.tocDir), [], name)
            return job

    def test_DB_lastTocDecides(self) -> None:
        last: int = 5
        self._refused("missing", lambda td: os.remove(os.path.join(td.directory, str(last))))
        self._refused("empty", lambda td: open(os.path.join(td.directory, str(last)), "w").close())
        self._refused("damaged", lambda td: self._toc(td, last, change=lambda t: t.update(body=t["body"][:50])))
        self._refused("FAILED", lambda td: self._toc(td, last, "FAILED"))
        self._refused("IDLE", lambda td: self._toc(td, last, "IDLE"))
        self._refused("other tape", lambda td: self._toc(td, last, change=lambda t: t["header"].update(fingerprint="another")))
        print("DB_LAST_TOC")

    def test_DC_missingFile(self) -> None:
        job: ReadJob = self._refused("no file 2", lambda td: os.remove(os.path.join(td.directory, "2")))
        reason: str = job._asdict()["messages"][0]
        self.assertNotIn("exit code -1", reason)       # the step that never started only follows, the one that failed is named
        print("DC_MISSING_FILE")

    def test_DD_firstTocSaysFailed(self) -> None:
        "A leading TOC that says FAILED, or CANCELLED (a cancelled write), refuses the restore before anything is made; the look is OPEN"
        for state, said in (("FAILED", "failed, the tape is not valid"), ("CANCELLED", "was cancelled, the tape is not valid")):
            with tempfile.TemporaryDirectory(dir=self.MOUNT if os.path.ismount(self.MOUNT) else None) as tmp:
                td, _ = self._written(tmp)
                self._toc(td, 0, state)
                job: ReadJob = ReadJob(td, os.path.join(tmp, "out"))
                job.open()
                with self.assertRaisesRegex(ValueError, said):
                    job.queue(self.PASSPHRASE)
                self.assertEqual(job.state, "OPEN")
                self.assertFalse(os.path.exists(os.path.join(tmp, "out")))
        print("DD_FIRST_TOC_FAILED")

    def test_DI_look(self) -> None:
        """
        The look at the leading TOC is queued and returns at once: RUNNING, then OPEN with the header, or FAILED with
        the reason. The job keeps what it found when the registry forgets the entries.
        """
        with tempfile.TemporaryDirectory(dir=self.MOUNT if os.path.ismount(self.MOUNT) else None) as tmp:
            td, write = self._written(tmp)
            job: ReadJob = ReadJob(td)
            self.assertEqual(job.state, "NEW")
            ids: list = job.look()
            self.assertEqual([Job.Get(i).action for i in ids], ["REWIND", "READ", "REWIND", "CHECK"])
            self.assertEqual(job.state, "RUNNING")
            self.assertTrue(Job.Wait(ids, 60))
            self.assertEqual((job.state, job.header["fingerprint"]), ("OPEN", write.toc.header.fingerprint))
            self.assertEqual(job.fingerprint, write.toc.header.fingerprint)      # no chip: that of the TOC
            self.assertIs(job.tape, td.tape)
            seen: dict = job._asdict()
            self.assertEqual((seen["runlist"], seen["target"], seen["messages"], seen["files"]), (Job.Get(ids[0]).runlist, "", [], []))
            self.assertEqual([(s["id"], s["action"]) for s in seen["steps"]], [(i, Job.Get(i).action) for i in ids])   # the look
            self.assertEqual(seen["steps"][3]["wait_for"], ids[1:3])      # the check waits for the read and the rewind
            Job.NewList(Job.DriveCaller(td.id))     # the next look of the drive
            self.assertRaises(LookupError, Job.Get, ids[0])
            self.assertEqual((job.state, job._asdict()), ("OPEN", seen))
            with self.assertRaisesRegex(RuntimeError, "looked at the tape already"):
                job.look()
            with self.assertRaisesRegex(ValueError, "No target directory"):
                job.queue(self.PASSPHRASE)          # nothing is restored into the working directory

            for content, why in (("not a TOC", "the first tape file is not a tbkd TOC"), (None, "dd: ")):
                if content is None:
                    os.remove(os.path.join(td.directory, "0"))          # nothing to read, as on a blank tape
                else:
                    with open(os.path.join(td.directory, "0"), "w") as f:
                        f.write(content)
                job = ReadJob(td)
                self.assertTrue(Job.Wait(job.look(), 60))
                data: dict = job._asdict()
                self.assertEqual((data["state"], data["header"], len(data["messages"])), ("FAILED", {}, 1), why)
                self.assertEqual(job.fingerprint, "")
                self.assertTrue(data["messages"][0].startswith("Cannot read the first TOC: " + why), data["messages"])
            # blocks larger than a TOC block, as a benchmark writes them: dd says ENOMEM, the look says what it means
            enomem = staticmethod(lambda entries: "dd: error reading '/dev/nst0': Cannot allocate memory")
            with unittest.mock.patch.object(ReadJob, "_failure", enomem):
                job = ReadJob(td)
                self.assertTrue(Job.Wait(job.look(), 60))
            self.assertEqual(job.messages, ["Cannot read the first TOC: the first tape file is not a tbkd TOC, its blocks are "
                                            "larger than 64K (a block size benchmark writes such)"])
        print("DI_LOOK")

    def test_DJ_afterTheLook(self) -> None:
        """
        A restore starts from a look that is done and reads it not again; the look stays open for the next one.
        validate=False compares no checksum: a damaged file is not noticed, as asked. The trailing TOC still decides.
        """
        with tempfile.TemporaryDirectory(dir=self.MOUNT if os.path.ismount(self.MOUNT) else None) as tmp:
            td, write = self._written(tmp, unencrypted=True)
            with open(os.path.join(td.directory, "1"), "r+b") as f:     # the largest file, plain on the tape
                f.seek(100)
                f.write(b"\xff\xff\xff\xff")
            look: ReadJob = ReadJob(td)
            self.assertTrue(Job.Wait(look.look(), 60))
            td.reads = []

            blind: ReadJob = ReadJob.after(look, os.path.join(tmp, "blind"))
            self.assertEqual((blind.state, blind.fingerprint, blind.header, blind.tape), ("OPEN", look.fingerprint, look.header, look.tape))
            blind.queue("", validate=False)
            self.assertTrue(blind.wait(60))
            self.assertEqual(blind.state, "COMPLETED", str(blind))
            self.assertEqual((blind.messages, blind._asdict()["validate"]), ([ReadJob.UNCHECKED], False))
            self.assertFalse(any("sha256" in e.command.cmd for e in blind._steps))            # no checksum made
            self.assertEqual(td.reads[0:2], ["0", "1"])                                         # past the first TOC once: not looked at again
            self.assertEqual(look.state, "OPEN")                                                 # the look stays for the next one

            checked: ReadJob = ReadJob.after(look, os.path.join(tmp, "checked"))
            checked.queue("")
            self.assertTrue(checked.wait(60))
            self.assertEqual(checked.state, "FAILED")                                            # the same damage, now found
            self.assertIn(FileState.MISMATCH, [f.state for f in checked.files])
            self.assertTrue(checked._asdict()["validate"])

            with open(os.path.join(td.directory, "0"), "w") as f:
                f.write("no TOC")
            failed: ReadJob = ReadJob(td)
            self.assertTrue(Job.Wait(failed.look(), 60))
            with self.assertRaisesRegex(RuntimeError, "no leading TOC"):
                ReadJob.after(failed, os.path.join(tmp, "none"))
        print("DJ_AFTER_THE_LOOK")

    def _stopAfterTheFirstFile(self, td: "FakeTape", tmp: str, abort: bool) -> ReadJob:
        "A restore that a request ends right after its first file was read"
        look: ReadJob = ReadJob(td)
        self.assertTrue(Job.Wait(look.look(), 60))
        job: ReadJob = ReadJob.after(look, os.path.join(tmp, "out"))
        job.queue(self.PASSPHRASE)
        first: list = [e for phase, e in job.files[0].entries if phase is FileState.READ]
        while first[0].state is not EntryState.COMPLETED:
            Job.Refresh()
        job.cancel(abort=abort)
        if not abort:
            self.assertEqual(job.state, "RUNNING")  # the rewind and the close are still to come
        self.assertTrue(job.wait(60))
        return job

    def test_DK_cancel(self) -> None:
        """
        A cancel ends the restore: the files read to their end are kept unchecked, the others are removed, the rewind
        and the close still run. A job that does not run is not cancelled.
        """
        with tempfile.TemporaryDirectory(dir=self.MOUNT if os.path.ismount(self.MOUNT) else None) as tmp:
            td, write = self._written(tmp)
            job: ReadJob = self._stopAfterTheFirstFile(td, tmp, abort=False)
            seen: dict = job._asdict()
            self.assertEqual((seen["state"], seen["messages"]), ("CANCELLED", [ReadJob.ENDED["CANCELLED"]]))
            states: dict = {f["path"]: f["state"] for f in seen["files"]}
            read: dict = {f.path.relPath: job._readToItsEnd(f) for f in job.files}
            self.assertEqual(states, {p: "UNCHECKED" if ok else "REMOVED" for p, ok in read.items()})
            self.assertEqual((states["b b.bin"], states["sub/c.bin"]), ("UNCHECKED", "REMOVED"))      # the first and the last on tape
            for f in write.folder.files:
                target: str = os.path.join(tmp, "out", f.path.relPath)
                self.assertEqual(os.path.exists(target), read[f.path.relPath], f.path.relPath)
            with open(write.folder.files[0].path.path, "rb") as a, open(os.path.join(tmp, "out", "b b.bin"), "rb") as b:
                self.assertEqual(a.read(), b.read())
            self.assertEqual([e.state for e in job._steps if e.always], [EntryState.COMPLETED] * 2)     # rewind and close
            self.assertEqual(job._passphrase, "")
            with self.assertRaisesRegex(ValueError, "not running"):
                job.cancel()
        print("DK_CANCEL")

    def test_DL_abort(self) -> None:
        "An abort ends the restore at once: no closing step runs, the target stays as it is and must not be trusted"
        with tempfile.TemporaryDirectory(dir=self.MOUNT if os.path.ismount(self.MOUNT) else None) as tmp:
            td, write = self._written(tmp)
            job: ReadJob = self._stopAfterTheFirstFile(td, tmp, abort=True)
            seen: dict = job._asdict()
            self.assertEqual((seen["state"], seen["messages"]), ("ABORTED", [ReadJob.ENDED["ABORTED"]]))
            self.assertNotIn("REMOVED", [f["state"] for f in seen["files"]])
            self.assertEqual(sorted(os.listdir(os.path.join(tmp, "out", "sub"))), ["c.bin", "d.bin"])     # made empty, never read
            self.assertEqual([e.state for e in job._steps if e.always], [EntryState.FAILED] * 2)
            self.assertEqual(job._passphrase, "")
        print("DL_ABORT")

    def test_DM_cancelTheLook(self) -> None:
        "A cancelled look rewinds and says why it found no TOC; a write cannot continue it"
        with tempfile.TemporaryDirectory(dir=self.MOUNT if os.path.ismount(self.MOUNT) else None) as tmp:
            td, write = self._written(tmp)
            td.rewindCommand = Command("sleep 0.3")
            job: ReadJob = ReadJob(td)
            ids: list = job.look()
            Job.Refresh()
            self.assertEqual(Job.Get(ids[0]).state, EntryState.RUNNING)
            job.cancel()
            self.assertTrue(Job.Wait(ids, 60))
            self.assertEqual([Job.Get(i).state for i in ids], [EntryState.FAILED, EntryState.FAILED, EntryState.COMPLETED, EntryState.COMPLETED])
            self.assertEqual((job.state, job.messages), ("CANCELLED", ["Cannot read the first TOC: cancelled on request"]))
        print("DM_CANCEL_THE_LOOK")

    def test_DN_refusedLeavesNothing(self) -> None:
        "A restore refused after its target files were made removes them again: another job of the tape, a file that cannot be made"
        with tempfile.TemporaryDirectory(dir=self.MOUNT if os.path.ismount(self.MOUNT) else None) as tmp:
            td, _ = self._written(tmp)
            out: str = os.path.join(tmp, "out")
            real = (Job.NewList, File.Restore)
            made: list = []
            def third(entry: dict, targetDir: str) -> File:
                if len(made) == 2:
                    raise ValueError("the third cannot be made")
                made.append(real[1](entry, targetDir))
                return made[-1]
            def busy(caller: str, runlist: str = "") -> str:
                raise JobBusy("a job of the tape runs")
            try:
                for patch, error in (({"NewList": busy}, JobBusy), ({"Restore": third}, ValueError)):
                    job: ReadJob = ReadJob(td, out)
                    job.open()
                    Job.NewList = patch.get("NewList", real[0])                         # type: ignore
                    File.Restore = staticmethod(patch.get("Restore", real[1]))          # type: ignore
                    with self.assertRaises(error):
                        job.queue(self.PASSPHRASE)
                    self.assertEqual([n for _, _, names in os.walk(out) for n in names], [], error)
                    self.assertEqual(job.entries, [])
                    Job.NewList, File.Restore = real[0], staticmethod(real[1])          # type: ignore
            finally:
                Job.NewList, File.Restore = real[0], staticmethod(real[1])              # type: ignore
        print("DN_REFUSED_LEAVES_NOTHING")

    def test_DO_stoppedWrite(self) -> None:
        """
        A tape whose write was stopped: refused up front if the library of this host holds its leading TOC but no
        trailing one, the look says so; a tape the library does not know fails where its data ends, and says how far
        """
        with tempfile.TemporaryDirectory(dir=self.MOUNT if os.path.ismount(self.MOUNT) else None) as tmp:
            td, _ = self._written(tmp)
            library: str = os.path.join(tmp, "tocs")
            with open(os.path.join(td.directory, "0")) as f:
                TableOfContent.keep(library, f.read(), "leading")         # the write began here and never ended
            job: ReadJob = ReadJob(td, os.path.join(tmp, "out"), tocDir=library)
            job.open()
            self.assertEqual(job.state, "OPEN")                             # a write may follow
            self.assertRegex(job.messages[-1], "^The tape is not valid, the write of this tape did not end")
            with self.assertRaisesRegex(ValueError, "did not end"):
                job.queue(self.PASSPHRASE)
            self.assertFalse(os.path.exists(os.path.join(tmp, "out")))

            shutil.rmtree(library)                                          # a tape written elsewhere
            with open(os.path.join(td.directory, "2"), "r+b") as f:        # the second file ends half way
                f.truncate(os.path.getsize(f.name) // 2)
            job = self._restore(td, tmp)
            self.assertEqual(job.state, "FAILED")
            self.assertRegex(job._asdict()["messages"][0],
                             r"^Reading .+ stopped after \d+ of \d+ bytes \(.+\): the write of this tape was stopped, or the drive cannot read it$")
        print("DO_STOPPED_WRITE")

    def test_DP_swappedTape(self) -> None:
        """
        A restore reads the leading TOC again before the first file: on another tape (swapped since the look) it reads
        nothing, says so and removes the target files it made
        """
        with tempfile.TemporaryDirectory(dir=self.MOUNT if os.path.ismount(self.MOUNT) else None) as tmp:
            td, _ = self._written(tmp)
            job: ReadJob = ReadJob(td, os.path.join(tmp, "out"))
            job.open()
            self._toc(td, 0, change=lambda t: t["header"].update(fingerprint="another-tape"))     # swapped since the look
            job.queue(self.PASSPHRASE)
            self.assertTrue(job.wait(60))
            self.assertEqual(job.state, "REFUSED")
            self.assertRegex(job._asdict()["messages"][0], r"^The tape in the drive is not the one the look read \(its leading TOC is "
                             r"another-tape of .+\): nothing was read, the heartbeat looks at the tape again$")
            self.assertEqual(len(job._asdict()["messages"]), 1)
            self.assertTrue(td._gather)                                         # the drive is asked again once it is idle
            reads: list = [e for f in job.files for phase, e in f.entries if phase is FileState.READ]
            self.assertEqual([e.command.didRun for e in reads], [False] * 4)    # no file was read
            self.assertEqual([n for _, _, names in os.walk(os.path.join(tmp, "out")) for n in names], [])
        print("DP_SWAPPED_TAPE")

    def test_DF_wrongPassphraseAndBlocksize(self) -> None:
        with tempfile.TemporaryDirectory(dir=self.MOUNT if os.path.ismount(self.MOUNT) else None) as tmp:
            td, _ = self._written(tmp)
            job: ReadJob = ReadJob(td, os.path.join(tmp, "out"))
            job.open()
            with self.assertRaises(TOC_WrongPassphrase):
                job.queue("not the passphrase")
            self.assertEqual(job.state, "OPEN")

            self._toc(td, 0, change=lambda t: t["header"].update(blocksize="1K; touch /tmp/pwned"))    # the header is clear text
            job = ReadJob(td, os.path.join(tmp, "out"))
            job.open()
            with self.assertRaisesRegex(ValueError, "Not a block size"):
                job.queue(self.PASSPHRASE)
            self.assertFalse(os.path.exists(os.path.join(tmp, "out")))
        print("DF_REFUSED")

    # === REAL DRIVE ==========================================================

    def _realDrive(self):
        if os.environ.get("TBKD_TEST_TAPE") != "1":
            self.skipTest("TBKD_TEST_TAPE=1 is not set: this test overwrites the tape in the drive")
        drives: list = TD_Pool().drives
        if not drives:
            self.skipTest("no tape drive")
        return drives[0]

    def test_E_realDriveRoundTrip(self) -> None:
        td = self._realDrive()
        Job.limit = 4
        with tempfile.TemporaryDirectory(dir=self.MOUNT) as tmp:
            src: str = self._input(tmp)
            tocs: str = os.path.join(tmp, "tocs"); os.makedirs(tocs)
            target: str = os.path.join(tmp, "restored")

            Fingerprint.format(td)
            write: WriteJob = WriteJob(src, td, self.PASSPHRASE, tocDir=tocs)    # never ejects
            write.queue()
            self.assertTrue(write.wait(600))
            self.assertEqual(write.state, "COMPLETED", str(write))

            job: ReadJob = ReadJob(td, target, tocDir=tocs)
            header: dict = job.open()
            self.assertEqual(header["state"], "IDLE")
            self.assertEqual(header["fingerprint"], write.toc.header.fingerprint)

            job.queue(self.PASSPHRASE)
            self.assertTrue(all(Job.Get(i).drive == td.id for i in job.entries))     # decrypt, checksum, closing step too
            self.assertTrue(job.wait(600))
            self.assertEqual(job.state, "COMPLETED", str(job))
            self.assertEqual(job.messages, [])

            for f in write.folder.files:
                with open(f.path.path, "rb") as a, open(os.path.join(target, f.path.relPath), "rb") as b:
                    self.assertEqual(a.read(), b.read(), f.path.relPath)
            self.assertEqual(sorted(n.split(".", 1)[1] for n in os.listdir(os.path.join(tocs, write.toc.header.fingerprint))),
                             ["leading.json", "leading.plain.json", "trailing.json", "trailing.plain.json"])
            self.assertEqual(td.state, TD_State.IDLE)                        # (reading the state derives the position)
            self.assertTrue(td.tape.begin_of_tape)                           # rewound, and still in the drive
        print("E_REAL_ROUND_TRIP")

    def test_F_wrongPassphraseQueuesNothing(self) -> None:
        td = self._realDrive()
        with tempfile.TemporaryDirectory(dir=self.MOUNT) as tmp:
            job: ReadJob = ReadJob(td, os.path.join(tmp, "restored"))
            job.open()
            with self.assertRaises(TOC_WrongPassphrase):
                job.queue("not the passphrase")
            self.assertEqual(job.state, "OPEN")
            self.assertFalse(os.path.exists(os.path.join(tmp, "restored")))
        print("F_WRONG_PASSPHRASE")


if __name__ == "__main__":
    unittest.main()
