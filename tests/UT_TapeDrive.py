import contextlib
import fcntl
import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import unittest

# Module imports
import backend.TD_Ioctl
from backend.TD_Ioctl import SCSI_Refused, TD_Ioctl, TD_Error
from backend.CallCommand import CallCommand
from backend.CartridgeMemory import CartridgeMemory
from backend.Command import Command
from backend.Job import EntryState, Job
from backend.Log import Log
from backend.Tape import Tape, E_Tape
from backend.TapeType import E_TapeType, TapeType
from backend.TapeDrive import TapeDrive, TD_State
from tests.fixtures import FakeTapeDrive


class UT_TapeDrive(unittest.TestCase):

    """Scenarios and reasons: docs/tests/UT_TapeDrive.md."""

    def setUp(self) -> None:
        Job.Stop()
        Job.Flush()

    def tearDown(self) -> None:
        Job.Flush()

    def _drive(self, tmp: str) -> TapeDrive:
        td: TapeDrive = FakeTapeDrive(os.path.join(tmp, "fake.bin"), "/dev/sg99")
        open(td.path, "wb").close()
        td.tapeOverride(Tape(TapeType.of(E_TapeType.LTO_8)))
        return td

    def test_A_commands(self) -> None:
        td: TapeDrive = FakeTapeDrive("/dev/nst0", "/dev/sg12", blocksize="384K")
        td.Rewind(); td.Eject(); td.Write("/in/some file", 11); td.Read("/out/x", 11)
        td.Read("/out/toc", count=4096)
        commands: list = [e.command.cmd for _, e in td.entries]

        self.assertEqual(commands[0], "TD_Ioctl.rewind('/dev/nst0')")
        self.assertEqual(commands[1], "TD_Ioctl.eject('/dev/nst0')")
        self.assertEqual(commands[2], "dd if='/in/some file' of='/dev/nst0' iflag=fullblock conv=nocreat status=none bs=384K")
        self.assertEqual(commands[3], "dd if='/dev/nst0' of='/out/x' status=none bs=64K")                 # no fullblock, see TapeDrive; the TOC block is the default
        self.assertEqual(commands[4], "dd if='/dev/nst0' of='/out/toc' status=none bs=64K count=4096")
        td.Read("/out/x", 11, checksum="openssl sha256 -r")
        self.assertEqual(td.entries[-1][1].command.cmd,                    # file and checksum in one pipe
                         "bash -o pipefail -c " + Command.quote("dd if='/dev/nst0' status=none bs=64K | tee '/out/x' | openssl sha256 -r"))
        self.assertTrue(all(e.tape == td.id for _, e in td.entries))      # one at a time per drive
        self.assertEqual([e.command.expected_ms for _, e in td.entries[:2]], [90_000, 20_000])     # rewind, eject: a time for the progress
        self.assertEqual([e.deadlineMs for _, e in td.entries[:2]], [600_000, 600_000])             # a hung drive is given up
        self.assertEqual(td.entries[2][1].deadlineMs, 0)                                           # a dd takes as long as the data are big
        self.assertFalse(any(c.startswith("mt ") for c in commands))
        self.assertTrue(all(e.command.env == {"LC_ALL": "C"} for _, e in td.entries[2:5]))     # dd speaks English
        self.assertFalse(any("sg_" in c or "/dev/sg" in c for c in commands))
        Job.Flush()      # nothing was started, the drive is a fake
        print(".A_COMMANDS")

    def test_AB_neverCreatesTheDevice(self) -> None:
        """The drive is gone: dd must fail and not make a regular file of its name"""
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = FakeTapeDrive(os.path.join(tmp, "nst_gone"), "")
            td.tapeOverride(Tape(TapeType.of(E_TapeType.LTO_8)))
            entries: list = [td.Write("/etc/hostname"), td.WriteRandom(1 << 20, 1 << 17)]
            self.assertTrue(Job.Wait(entries, 20))
            self.assertEqual([Job.Get(e).state for e in entries], [EntryState.FAILED] * 2)
            self.assertFalse(os.path.exists(td.path))
        print("AB_NEVER_CREATES")

    def test_B_stateIsDerived(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            td.rewindCommand = Command("true")
            src: str = os.path.join(tmp, "src")
            with open(src, "w") as f:
                f.write("data")

            self.assertEqual(td.state, TD_State.IDLE)
            rewind: str = td.Rewind()
            write: str = td.Write(src, dependsOn=rewind)
            self.assertEqual(td.state, TD_State.QUEUED)

            self.assertTrue(Job.Wait([write], 10))
            self.assertEqual(td.state, TD_State.IDLE)
            self.assertFalse(td.tape.begin_of_tape)             # the last step was a write

            self.assertTrue(Job.Wait([td.Rewind()], 10))
            self.assertEqual(td.state, TD_State.IDLE)
            self.assertTrue(td.tape.begin_of_tape)
            self.assertEqual(td.tape.state, E_Tape.ONLINE)
        print("B_STATE_DERIVED")

    def test_C_overrideIsATemplate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            td.rewindCommand = Command("true")
            first: str = td.Rewind()
            second: str = td.Rewind()       # the same override again, in the same queue
            self.assertIsNot(Job.Get(first).command, Job.Get(second).command)
            self.assertTrue(Job.Wait([first, second], 10))
        print("C_TEMPLATE")

    def test_D_errorUntilNextGoodStep(self) -> None:
        "A failed step leaves the drive ERROR, with the reason in `error`, until the next step goes well"
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            self.assertTrue(Job.Wait([td.Write(os.path.join(tmp, "does-not-exist"))], 10))
            self.assertEqual(td.state, TD_State.ERROR)
            self.assertRegex(td._asdict()["error"], r"^WRITE failed: .*does-not-exist")       # the reason, not only the state

            td.rewindCommand = Command("true")
            self.assertTrue(Job.Wait([td.Rewind()], 10))
            self.assertEqual((td.state, td._asdict()["error"]), (TD_State.IDLE, ""))
        print("D_ERROR_CLEARED")

    def test_F_blocksizes(self) -> None:
        self.assertEqual([TapeDrive.blockBytes(b) for b in ("512", "256K", "1M")], [512, 256 * 1024, 1 << 20])
        for bad in ("", "0", "1G", "1K; reboot", "-1", "1 K", "$(x)", "1K\n"):
            with self.assertRaises(ValueError, msg=bad):
                TapeDrive.blockBytes(bad)
        self.assertEqual(TapeDrive.TOC_BLOCK, "64K")        # a TOC is always this, whatever the drive writes for the files

        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            self.assertEqual(td.blocksize, "128K")
            td.Write("/x", blocksize="256K"); td.Read("/y", blocksize="4M")
            commands: list = [e.command.cmd for _, e in td.entries]
            self.assertIn("bs=256K", commands[0])
            self.assertIn("bs=4M", commands[1])
        print("F_BLOCKSIZES")

    def test_G_rewindAnswers(self) -> None:
        for code, state in ((TD_Ioctl.NO_MEDIUM, TD_State.NO_TAPE), (TD_Ioctl.BUSY, TD_State.BUSY), (TD_Ioctl.NOT_READY, TD_State.NOT_READY), (1, TD_State.ERROR)):
            with tempfile.TemporaryDirectory() as tmp:
                td: TapeDrive = self._drive(tmp)
                td.rewindCommand = Command("sh -c 'exit " + str(code) + "'")
                self.assertTrue(Job.Wait([td.Rewind()], 10))
                self.assertEqual(td.state, state)
                self.assertEqual(td.tape.state, E_Tape.NO_TAPE if state is TD_State.NO_TAPE else E_Tape.ONLINE)

                td.rewindCommand = Command("true")                          # a tape was inserted, or the other one is done
                self.assertTrue(Job.Wait([td.Rewind()], 10))
                self.assertEqual((td.state, td.tape.state), (TD_State.IDLE, E_Tape.ONLINE))
        # a dd that happens to end with the same number is an ordinary error
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(TapeDrive._failure(TD_State.WRITE, TD_Ioctl.BUSY), TD_State.ERROR)
        print("G_REWIND_ANSWERS")

    def test_GB_rewindIsACall(self) -> None:
        """
        Rewind and eject are calls of TD_Ioctl in the queue, what the driver refuses is the state of the drive. After an
        eject the cartridge is UNLOADED: it stays in the drive until it is taken out.
        """
        real = (TD_Ioctl.rewind, TD_Ioctl.eject)
        called: list = []
        try:
            TD_Ioctl.rewind = lambda device: called.append(("rewind", device))             # type: ignore
            def refuse(device):
                raise TD_Error(TD_Ioctl.NO_MEDIUM, "eject " + device + ": ENOMEDIUM")
            TD_Ioctl.eject = refuse                                                         # type: ignore
            td: TapeDrive = TapeDrive("/dev/null", "")
            td.tapeOverride(Tape(TapeType.of(E_TapeType.LTO_3)))
            self.assertTrue(td.tape.override)
            td.refreshTape()
            self.assertEqual(td.tape.type.type, E_TapeType.LTO_3)                          # an operator's word is not asked again
            entry: str = td.Rewind()
            self.assertIsInstance(Job.Get(entry).command, CallCommand)
            self.assertTrue(Job.Wait([entry], 10))
            self.assertEqual((called, td.state, td.tape.begin_of_tape), ([("rewind", "/dev/null")], TD_State.IDLE, True))

            TD_Ioctl.eject = lambda device: called.append(("eject", device))               # type: ignore
            self.assertTrue(Job.Wait([td.Eject()], 10))
            self.assertEqual((td.state, td.tape.state, td.tape.override), (TD_State.IDLE, E_Tape.UNLOADED, False))     # still in the drive, not loaded

            TD_Ioctl.eject = refuse                                                         # type: ignore
            entry = td.Eject()
            self.assertTrue(Job.Wait([entry], 10))
            self.assertEqual((td.state, td.tape.state, td.tape.override), (TD_State.NO_TAPE, E_Tape.NO_TAPE, False))     # a new, empty tape
            self.assertEqual(Job.Get(entry).command.stderr, ["eject /dev/null: ENOMEDIUM"])
        finally:
            TD_Ioctl.rewind, TD_Ioctl.eject = real
        print("GB_REWIND_IS_A_CALL")

    @staticmethod
    def _sense(key: int, asc: int, ascq: int) -> bytes:
        "Fixed format sense data, as the LTO-3 sent it (18 bytes and the vendor's padding)"
        return bytes([0x70, 0, key, 0, 0, 0, 0, 0x58, 0, 0, 0, 0, asc, ascq, 0x30, 0, 0x10, 0x12]) + bytes(8)

    def test_GC_senseOfAnEmptyDrive(self) -> None:
        "What TEST UNIT READY says (measured on an LTO-3) tells a drive without a cartridge from one that loads, and the rewind answers it"
        import errno
        real = (TD_Ioctl._scsi, TD_Ioctl._operate, TD_Ioctl._status)
        try:
            def refused(sense: bytes):
                def scsi(device, cdb, size=0, data=b"", timeoutMs=0):
                    raise SCSI_Refused("SCSI command 0x00 refused: status 0x02, host 0x00, driver 0x08, sense " + sense.hex(), sense)
                return scsi
            def eio(operation, device):
                raise OSError(errno.EIO, "Input/output error")
            TD_Ioctl._operate = eio                                                         # type: ignore
            TD_Ioctl._status = lambda device: {"online": False, "noTape": False}            # type: ignore

            for (key, asc, ascq), code in (((2, 0x3A, 0), TD_Ioctl.NO_MEDIUM), ((2, 0x04, 0x02), TD_Ioctl.UNLOADED),
                                           ((2, 0x04, 0x01), TD_Ioctl.NOT_READY), ((2, 0x04, 0x00), TD_Ioctl.NOT_READY),
                                           ((3, 0x11, 0), TD_Ioctl.NOT_READY)):         # a sense we do not know: the software fallback
                TD_Ioctl._scsi = refused(self._sense(key, asc, ascq))                       # type: ignore
                self.assertEqual(TD_Ioctl.ready("/dev/x"), {"ready": False, "sense_key": key, "asc": asc, "ascq": ascq})
                with self.assertRaises(TD_Error) as e:
                    TD_Ioctl.rewind("/dev/x")
                self.assertEqual(e.exception.exitCode, code, (key, asc, ascq))

            TD_Ioctl._scsi = lambda *a, **k: b""                                            # type: ignore
            self.assertEqual(TD_Ioctl.ready("/dev/x"), {"ready": True})
            with self.assertRaises(TD_Error) as e:                                          # ready, so EIO is an ordinary error
                TD_Ioctl.rewind("/dev/x")
            self.assertEqual(e.exception.exitCode, 1)

            TD_Ioctl._scsi = refused(b"")                                                   # the drive says nothing
            with self.assertRaises(TD_Error):
                TD_Ioctl.ready("/dev/x")
            with self.assertRaises(TD_Error) as e:
                TD_Ioctl.rewind("/dev/x")
            self.assertEqual(e.exception.exitCode, TD_Ioctl.NOT_READY)                      # as before: neither ready nor empty
        finally:
            TD_Ioctl._scsi, TD_Ioctl._operate, TD_Ioctl._status = real
        print("GC_SENSE")

    def test_GC2_log(self) -> None:
        "What an operator did and what the drive refused is in the log of the domain TAPE"
        out: io.StringIO = io.StringIO()
        Log.setup("", out, journal=True)
        real = (TD_Ioctl.rewind, TD_Ioctl.eject)
        try:
            TD_Ioctl.rewind = lambda device: None                                           # type: ignore
            def refuse(device):
                raise TD_Error(TD_Ioctl.NO_MEDIUM, "eject " + device + ": ENOMEDIUM")
            TD_Ioctl.eject = refuse                                                         # type: ignore
            td: TapeDrive = TapeDrive("/dev/null", "")
            td.tapeOverride(Tape(TapeType.of(E_TapeType.LTO_3)))
            self.assertTrue(Job.Wait([td.Rewind(), td.Eject()], 10))
            td.state
            lines: list = out.getvalue().splitlines()
        finally:
            TD_Ioctl.rewind, TD_Ioctl.eject = real                                          # type: ignore
            Log.setup("", io.StringIO(), journal=True)
        def line(level: int, what: str) -> str:
            return f"<{level}>TAPE  " + what.ljust(29) + "/dev/null"

        for what in ("OVERRIDE ONLINE", "REWIND QUEUED", "EJECT QUEUED"):
            self.assertIn(line(6, what), lines)
        at: int = lines.index(line(3, "EJECT FAILED"))
        self.assertEqual(lines.count(line(3, "EJECT FAILED")), 1, lines)            # once, however often the state is asked
        self.assertIn("exit code ", lines[at + 1])
        self.assertTrue(lines[at + 2].endswith("NO_TAPE"), lines)
        self.assertTrue(lines[-1].endswith("ENOMEDIUM"), lines)
        self.assertNotIn(line(6, "EJECT COMPLETED"), lines)
        print("GC2_LOG")

    def test_GC3_neverRan(self) -> None:
        """
        A step that never ran, its job ended before, says nothing about the drive: no FAILED in the log, no state.
        Nor does one that was ended on request while it ran: only the tape is no longer known to be at its begin.
        """
        out: io.StringIO = io.StringIO()
        Log.setup("", out, journal=True)
        self.addCleanup(Log.setup, "", io.StringIO(), journal=True)
        td: FakeTapeDrive = FakeTapeDrive("/dev/null", "", tape=Tape(TapeType.of(E_TapeType.LTO_3)))
        td.rewindCommand = Command("sleep 30")
        rewind: str = td.Rewind(runlist="r")
        eject: str = td.Eject(runlist="r")
        Job.Refresh()
        Job.Cancel([Job.Get(rewind), Job.Get(eject)])
        self.assertTrue(Job.Wait([rewind, eject], 10))
        self.assertEqual((td.state, td.tape.begin_of_tape), (TD_State.IDLE, False))     # the rewind ran and was ended
        self.assertNotIn("REWIND FAILED", out.getvalue())
        self.assertNotIn("EJECT FAILED", out.getvalue())            # it never ran
        print("GC3_NEVER_RAN")

    def test_GD_unloadedAndLoad(self) -> None:
        "A cartridge in the drive that is not loaded is told from an empty drive and from one that loads; Load() brings it up"
        base: dict = {"noTape": False, "writeProtect": False, "beginOfTape": False, "online": False, "density": 0, "blocksize": 0}
        real = (TD_Ioctl.status, TD_Ioctl.serial, TD_Ioctl.ready, TD_Ioctl.load)
        answer: dict = {}
        try:
            TD_Ioctl.status = lambda device: dict(base)                                     # type: ignore
            TD_Ioctl.serial = lambda device: ""                                             # type: ignore
            def ready(device):
                if not answer:
                    raise TD_Error(1, "no sense")
                return answer
            TD_Ioctl.ready = ready                                                          # type: ignore
            td: TapeDrive = TapeDrive("/dev/null", "")
            for sense, state in (({"ready": False, "sense_key": 2, "asc": 0x04, "ascq": 0x02}, E_Tape.UNLOADED),
                                 ({"ready": False, "sense_key": 2, "asc": 0x04, "ascq": 0x01}, E_Tape.NOT_READY),
                                 ({"ready": False, "sense_key": 2, "asc": 0x3A, "ascq": 0}, E_Tape.NO_TAPE),
                                 ({}, E_Tape.NOT_READY)):                                   # a drive that says nothing: not ready, as before
                answer.clear(); answer.update(sense)
                td.error = ""
                td.refreshTape()
                self.assertEqual(td.tape.state, state, sense)
                self.assertEqual(td.error, "")                                              # the sense is a help, its failure no error

            answer.update({"ready": False, "sense_key": 2, "asc": 0x04, "ascq": 0x02})
            td.refreshTape()
            td.refreshTape = lambda: None                                                   # type: ignore
            with self.assertRaisesRegex(ValueError, "not loaded"):
                td.requireTape()

            called: list = []
            TD_Ioctl.load = lambda device: called.append(device)                            # type: ignore
            self.assertTrue(Job.Wait([td.Load()], 10))
            self.assertEqual((called, td.state, td.tape.state, td.tape.begin_of_tape), (["/dev/null"], TD_State.IDLE, E_Tape.ONLINE, False))      # only a rewind says: begin of tape

            def refuse(device):
                raise TD_Error(TD_Ioctl.UNLOADED, "load " + device + ": EIO")
            TD_Ioctl.load = refuse                                                          # type: ignore
            self.assertTrue(Job.Wait([td.Load()], 10))
            self.assertEqual(td.state, TD_State.UNLOADED)
        finally:
            TD_Ioctl.status, TD_Ioctl.serial, TD_Ioctl.ready, TD_Ioctl.load = real
        print("GD_UNLOADED_AND_LOAD")

    def test_GE_loadGathersTheTape(self) -> None:
        "After a Load the drive asks what tape it is, and `tape` is current without anybody reading `state` first"
        online: dict = {"noTape": False, "writeProtect": True, "beginOfTape": False, "online": True, "density": 0x5E, "blocksize": 0}
        unloaded: dict = dict(online, online=False, density=0, writeProtect=False)
        real = (TD_Ioctl.status, TD_Ioctl.serial, TD_Ioctl.ready, TD_Ioctl.load)
        asked: dict = {"status": unloaded}
        try:
            TD_Ioctl.status = lambda device: dict(asked["status"])                          # type: ignore
            TD_Ioctl.serial = lambda device: ""                                             # type: ignore
            TD_Ioctl.ready = lambda device: {"ready": False, "sense_key": 2, "asc": 0x04, "ascq": 0x02}   # type: ignore
            td: TapeDrive = TapeDrive("/dev/null", "")
            self.assertEqual((td.tape.state, td.tape.cartridgeMemory.entry), (E_Tape.UNLOADED, ""))     # no tape, no chip

            def load(device):
                asked["status"] = online                                                    # the cartridge is up now
            TD_Ioctl.load = load                                                            # type: ignore
            self.assertTrue(Job.Wait([td.Load()], 10))
            tape: Tape = td.tape                                                            # no `td.state` before
            self.assertEqual((tape.state, tape.type.type, tape.write_protect, tape.begin_of_tape),
                             (E_Tape.WRITE_PROTECT, E_TapeType.LTO_8, True, False))
            self.assertEqual(tape.cartridgeMemory.device, "/dev/null")
            entry: str = tape.cartridgeMemory.entry                                         # the chip is queued to be read, nobody asked
            self.assertNotEqual(entry, "")
            self.assertEqual(Job.Get(entry).tape, td.id)
            Job.Wait([entry], 10)
        finally:
            TD_Ioctl.status, TD_Ioctl.serial, TD_Ioctl.ready, TD_Ioctl.load = real
        print("GE_LOAD_GATHERS_THE_TAPE")

    def test_GI_poll(self) -> None:
        """the heartbeat: a busy drive is left alone, the chip is read when another tape is found, a free drive is reserved again;
        one the operator released is not asked at all"""
        asked: list = []
        online: dict = {"noTape": False, "writeProtect": False, "beginOfTape": True, "online": True, "density": 0x44, "blocksize": 0}
        tape: dict = dict(online)
        holder: dict = {"keys": [], "holder": "", "mine": False}
        real = (TD_Ioctl.status, TD_Ioctl.serial, TD_Ioctl.reservation, TD_Ioctl.reserve, TD_Ioctl.release, TD_Ioctl.rewind, TD_Ioctl.ready)
        Job.Flush()
        try:
            TD_Ioctl.status = lambda device: asked.append("status") or dict(tape)           # type: ignore
            TD_Ioctl.serial = lambda device: asked.append("serial") or "S1"                 # type: ignore
            TD_Ioctl.reservation = lambda device: asked.append("reservation") or dict(holder)   # type: ignore
            TD_Ioctl.reserve = lambda device: asked.append("reserve")                       # type: ignore
            TD_Ioctl.release = lambda device: asked.append("release")                       # type: ignore
            TD_Ioctl.rewind = lambda device: None                                           # type: ignore
            TD_Ioctl.ready = lambda device: {}                                              # type: ignore
            td: TapeDrive = TapeDrive("/dev/null", "")
            chip: str = td.tape.cartridgeMemory.entry                                       # queued when the tape was found
            rewind: str = td.Rewind()
            asked.clear()
            td.poll()                                                                       # busy: nothing is asked
            self.assertEqual(asked, [])
            Job.Wait([chip, rewind], 10)

            before = td.tape
            td.poll()
            self.assertEqual(asked, ["reservation", "reserve", "reservation", "status"])    # nobody held it; the serial is known
            self.assertIs(td.tape, before)                                                  # the same tape: nothing is forgotten
            self.assertEqual(td.tape.cartridgeMemory.entry, chip)                           # and the chip not read again

            holder.update(holder="aa", mine=False)
            asked.clear()
            td.poll()
            self.assertEqual(asked, ["reservation", "status"])                              # somebody else's stays theirs
            tape.update(writeProtect=True)
            td.poll()
            self.assertIsNot(td.tape, before)                                               # it looks different: read anew
            self.assertNotEqual(td.tape.cartridgeMemory.entry, chip)
            Job.Wait([td.tape.cartridgeMemory.entry], 10)

            holder.update(holder="")
            td.release()
            asked.clear()
            td.poll()
            self.assertEqual(asked, [])                                                     # given back: not even asked
            td.reserve()
            asked.clear()
            td.poll()
            self.assertIn("reserve", asked)
        finally:
            (TD_Ioctl.status, TD_Ioctl.serial, TD_Ioctl.reservation, TD_Ioctl.reserve, TD_Ioctl.release, TD_Ioctl.rewind,
             TD_Ioctl.ready) = real
            Job.Flush()
        print("GI_POLL")

    def test_GF_reservation(self) -> None:
        "The drive is reserved with the key of the machine: what is sent, what a conflict says, what the drive reports"
        sent: list = []
        real = (TD_Ioctl._scsi, TD_Ioctl.MACHINE_ID, TD_Ioctl.status, TD_Ioctl.serial, TD_Ioctl.ready)
        answers: list = []
        try:
            def scsi(device, cdb, size=0, data=b"", timeoutMs=0):
                sent.append((cdb.hex(), data.hex()))
                if isinstance(answers[0:1] and answers[0], Exception):
                    raise answers.pop(0)
                return answers.pop(0) if size else b""
            TD_Ioctl._scsi = staticmethod(scsi)                                             # type: ignore
            with tempfile.TemporaryDirectory() as tmp:
                TD_Ioctl.MACHINE_ID = os.path.join(tmp, "machine-id")
                self.assertEqual(TD_Ioctl.key(), b"tbkd\0\0\0\0")                           # no machine id
                with open(TD_Ioctl.MACHINE_ID, "w") as f:
                    f.write("b1e69a4a26a2467e8c8f0d3b6e3f1a22\n")
                key: bytes = TD_Ioctl.key()
                self.assertEqual(key.hex(), "b1e69a4a26a2467e")

                TD_Ioctl.reserve("/dev/nst0")                                               # register (6), then reserve (1, type 3)
                zero: str = "00" * 8
                self.assertEqual(sent, [("5f06000000000000180" + "0", zero + key.hex() + zero),
                                        ("5f01030000000000180" + "0", key.hex() + zero + zero)])
                sent.clear()
                TD_Ioctl.release("/dev/nst0")                                               # release (2), then register key 0
                self.assertEqual(sent, [("5f02030000000000180" + "0", key.hex() + zero + zero),
                                        ("5f06000000000000180" + "0", zero + zero + zero)])

                answers[:] = [SCSI_Refused("SCSI command 0x5f refused: status 0x18", b"", 0x18)]
                with self.assertRaises(TD_Error) as conflict:
                    TD_Ioctl.reserve("/dev/nst0")
                self.assertEqual(conflict.exception.exitCode, TD_Ioctl.RESERVED)

                other: bytes = bytes.fromhex("1111111111111111")
                answers[:] = [(1).to_bytes(4, "big") + (16).to_bytes(4, "big") + key + other,
                              (1).to_bytes(4, "big") + (16).to_bytes(4, "big") + other + bytes(8)]
                self.assertEqual(TD_Ioctl.reservation("/dev/nst0"), {"keys": [key.hex(), other.hex()], "holder": other.hex(), "mine": False})
                answers[:] = [(2).to_bytes(4, "big") + (0).to_bytes(4, "big"), (2).to_bytes(4, "big") + (0).to_bytes(4, "big")]
                self.assertEqual(TD_Ioctl.reservation("/dev/nst0"), {"keys": [], "holder": "", "mine": False})

            TD_Ioctl.status = lambda device: {"noTape": True, "writeProtect": False, "beginOfTape": False, "online": False, "density": 0, "blocksize": 0}    # type: ignore
            TD_Ioctl.serial = lambda device: ""                                             # type: ignore
            TD_Ioctl.ready = lambda device: {}                                              # type: ignore
            held: dict = {"keys": ["aa"], "holder": "aa", "mine": True}
            real_pr = (TD_Ioctl.reserve, TD_Ioctl.release, TD_Ioctl.reservation)
            try:
                TD_Ioctl.reservation = lambda device: dict(held)                            # type: ignore
                td: TapeDrive = TapeDrive("/dev/null", "")
                self.assertEqual(td.reservation, held)                                      # a drive is asked who holds it, when it is made

                def refuse(device):
                    raise TD_Error(TD_Ioctl.RESERVED, "reserve " + device + ": Reservation conflict")
                TD_Ioctl.reserve = refuse                                                   # type: ignore
                self.assertFalse(td.reserve())
                self.assertIn("Reservation conflict", td.error)
                TD_Ioctl.reserve = lambda device: None                                      # type: ignore
                self.assertTrue(td.reserve())
                self.assertEqual(json.loads(str(td))["reservation"], held)
                self.assertEqual(TapeDrive.FAILURES[TD_Ioctl.RESERVED], TD_State.RESERVED)
            finally:
                TD_Ioctl.reserve, TD_Ioctl.release, TD_Ioctl.reservation = real_pr
        finally:
            TD_Ioctl._scsi, TD_Ioctl.MACHINE_ID, TD_Ioctl.status, TD_Ioctl.serial, TD_Ioctl.ready = real
        print("GF_RESERVATION")

    def test_GG_noQuestionWhileBusy(self) -> None:
        "A drive with orders is not asked (a question between two dd would make the next one fail with EBUSY); when it is idle it is"
        asked: list = []
        online: dict = {"noTape": False, "writeProtect": False, "beginOfTape": True, "online": True, "density": 0x44, "blocksize": 0}
        real = (TD_Ioctl.status, TD_Ioctl.serial, TD_Ioctl.reservation, TD_Ioctl.rewind, TD_Ioctl.load)
        Job.Flush()
        try:
            TD_Ioctl.status = lambda device: asked.append("status") or dict(online)         # type: ignore
            TD_Ioctl.serial = lambda device: asked.append("serial") or "S1"                 # type: ignore
            TD_Ioctl.reservation = lambda device: asked.append("reservation") or {}         # type: ignore
            TD_Ioctl.rewind = lambda device: None                                           # type: ignore
            TD_Ioctl.load = lambda device: None                                             # type: ignore
            td: TapeDrive = TapeDrive("/dev/null", "")
            Job.Flush()                                                                     # the chip of the new tape waits in the queue
            self.assertEqual(sorted(asked), ["reservation", "serial", "status"])

            asked.clear()
            rewind: str = td.Rewind()                                                       # an order waits: nobody asks
            td.refreshTape(); td.refreshDrive(); td.reserve(); td.requireTape()
            self.assertEqual((asked, td.serial, td.tape.state), ([], "S1", E_Tape.ONLINE))   # what is known stays

            load: str = td.Load()
            self.assertTrue(Job.Wait([rewind, load], 10))                                   # the load is over, the drive is idle
            self.assertEqual(td.state, TD_State.IDLE)
            self.assertIn("status", asked)                                                  # and now it is asked what tape it is
            self.assertEqual((td.tape.state, td.tape.begin_of_tape), (E_Tape.ONLINE, False))
        finally:
            TD_Ioctl.status, TD_Ioctl.serial, TD_Ioctl.reservation, TD_Ioctl.rewind, TD_Ioctl.load = real
            Job.Flush()
        print("GG_NO_QUESTION_WHILE_BUSY")

    def test_GH_hungDriveIsGivenUp(self) -> None:
        "A rewind that never returns is KILLED after its deadline, the queue goes on, and then the state says error"
        import threading
        stuck = threading.Event()
        real = TD_Ioctl.rewind
        try:
            TD_Ioctl.rewind = lambda device: stuck.wait(30)                               # type: ignore
            self.assertEqual(TapeDrive.DEADLINE_MS[TD_State.REWIND], 600_000)
            td: TapeDrive = FakeTapeDrive("/dev/null", "")
            td._ioctl = lambda operation: CallCommand(getattr(TD_Ioctl, operation), td.path)     # type: ignore
            hung: str = td.Rewind(deadlineMs=200)
            after: str = Job.Add(Command("true"), tape=td.id)
            self.assertTrue(Job.Wait([hung, after], 10))
            self.assertEqual((Job.Get(hung).state, Job.Get(after).state), (EntryState.KILLED, EntryState.COMPLETED))
            self.assertEqual(td.state, TD_State.ERROR)
        finally:
            stuck.set()
            TD_Ioctl.rewind = real
            Job.Flush()
        print("GH_HUNG_DRIVE_GIVEN_UP")

    def test_GJ_stepsAreKept(self) -> None:
        "The drive keeps its steps until it has taken them over: the registry may forget them before anybody looked"
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            td.rewindCommand = Command("true")
            self.assertTrue(Job.Wait([td.Rewind()], 10))
            Job.Recycle(Job.PollCaller())                       # as the heartbeat does: a step without a runlist is what the host asked
            self.assertEqual(Job.Registry(), {})
            self.assertEqual((td.state, td.tape.begin_of_tape, td.entries), (TD_State.IDLE, True, []))     # taken over all the same, once

            td.rewindCommand = Command("sh -c 'exit 1'")
            self.assertTrue(Job.Wait([td.Rewind()], 10))
            Job.Recycle(Job.PollCaller())
            self.assertEqual((td.state, td.state), (TD_State.ERROR, TD_State.ERROR))    # a failure too, and it stays

            td.Rewind()
            self.assertEqual(td.state, TD_State.QUEUED)
            Job.Flush()                                         # gone before it ran: it never ends, and says nothing
            self.assertEqual((td.state, td.entries), (TD_State.ERROR, []))
        print("GJ_STEPS_ARE_KEPT")

    def test_GK_ordersOfTheDrive(self) -> None:
        """
        The state is what the queue holds for the drive, whoever queued it: a chip read is an order like a step, and
        the drive does not say IDLE while it refuses for its orders. The chip is optional: its failure is not the drive's.
        """
        stuck = threading.Event()

        class Chip:
            @staticmethod
            def readAttributes(device: str) -> bytes:
                stuck.wait(10)
                raise TD_Error(1, "READ ATTRIBUTE refused")

        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            chip: CartridgeMemory = CartridgeMemory(td.path, td.id, ioctl=Chip)
            entry: str = chip.read()
            self.assertEqual((td.state, Job.Occupied(td.id)), (TD_State.QUEUED, True))
            Job.Refresh()
            self.assertEqual(td.state, TD_State.READ_ATTRIBUTES)
            stuck.set()
            self.assertTrue(Job.Wait([entry], 10))
            self.assertEqual(Job.Get(entry).state, EntryState.FAILED)
            self.assertEqual((td.state, Job.Occupied(td.id)), (TD_State.IDLE, False))
            self.assertIn("READ ATTRIBUTE failed", chip.error)
        print("GK_ORDERS_OF_THE_DRIVE")

    def test_GL_anotherTape(self) -> None:
        "What the last step found belongs to the tape it found it with: another tape clears it. recheck() asks again"
        status: dict = {"noTape": True, "writeProtect": False, "beginOfTape": False, "online": False, "density": 0, "blocksize": 0}
        real = (TD_Ioctl.status, TD_Ioctl.serial, TD_Ioctl.ready, TD_Ioctl.rewind, TD_Ioctl.readAttributes)
        try:
            TD_Ioctl.status = lambda device: dict(status)                                   # type: ignore
            TD_Ioctl.serial = lambda device: ""                                             # type: ignore
            TD_Ioctl.ready = lambda device: {"ready": False, "sense_key": 2, "asc": 0x3A, "ascq": 0}     # type: ignore

            def rewind(device):
                raise TD_Error(TD_Ioctl.NO_MEDIUM, "rewind " + device + ": ENOMEDIUM")
            TD_Ioctl.rewind = rewind                                                        # type: ignore
            TD_Ioctl.readAttributes = lambda device: b""                                    # type: ignore
            td: TapeDrive = TapeDrive("/dev/null", "")
            self.assertTrue(Job.Wait([td.Rewind()], 10))
            self.assertEqual((td.state, td.tape.state), (TD_State.NO_TAPE, E_Tape.NO_TAPE))
            td.refreshTape(reread=False)
            self.assertEqual(td.state, TD_State.NO_TAPE)                                    # the same: it stays
            status.update(noTape=False, online=True, density=0x5E)
            td.refreshTape(reread=False)                                                    # a tape was inserted
            self.assertTrue(Job.Wait([td.tape.cartridgeMemory.entry], 10))
            self.assertEqual((td.state, td.tape.state), (TD_State.IDLE, E_Tape.ONLINE))
            seen: Tape = td.tape
            td.refreshTape(reread=False)
            self.assertIs(td.tape, seen)                                                    # it looks the same
            td.recheck()                                                                    # a job found another one
            self.assertEqual(td.state, TD_State.IDLE)
            self.assertIsNot(td.tape, seen)                                                 # asked again, the chip too
            self.assertTrue(Job.Wait([td.tape.cartridgeMemory.entry], 10))
        finally:
            TD_Ioctl.status, TD_Ioctl.serial, TD_Ioctl.ready, TD_Ioctl.rewind, TD_Ioctl.readAttributes = real
        print("GL_ANOTHER_TAPE")

    def test_H_ioctlHelper(self) -> None:
        import errno
        self.assertEqual([TD_Ioctl.exitCode(n) for n in (errno.ENOMEDIUM, errno.EBUSY, errno.EIO)], [10, 11, 1])
        with tempfile.TemporaryDirectory() as tmp:
            plain: str = os.path.join(tmp, "not a tape")
            open(plain, "wb").close()
            # a rewind also switches to variable block mode, after the rewind; an eject does not
            real = fcntl.ioctl
            realStatus, realReady = TD_Ioctl._status, TD_Ioctl.ready
            calls: list = []
            try:
                fcntl.ioctl = lambda fd, request, data: calls.append((request, data))      # type: ignore
                TD_Ioctl.rewind(plain)
                TD_Ioctl.eject(plain)
                TD_Ioctl.load(plain)
                self.assertEqual(calls, [(TD_Ioctl.MTIOCTOP, struct.pack("hi", op, count)) for op, count in ((6, 1), (20, 0), (7, 1), (30, 1))])

                def refusing(fd, request, data):        # the drive takes the rewind but not the mode
                    if struct.unpack("hi", data)[0] == TD_Ioctl.MTSETBLK:
                        raise OSError(errno.EIO, "refused")
                fcntl.ioctl = refusing        # type: ignore

                # EIO of a rewind, a drive that says nothing: not ready (neither online nor empty), or an ordinary error
                def silent(device):
                    raise TD_Error(1, "no sense")
                TD_Ioctl.ready = silent                                                         # type: ignore
                for online, noTape, code in ((False, False, TD_Ioctl.NOT_READY), (True, False, 1), (False, True, 1)):
                    TD_Ioctl._status = lambda device: {"online": online, "noTape": noTape}      # type: ignore
                    with self.assertRaisesRegex(TD_Error, "rewind .*EIO") as refused:
                        TD_Ioctl.rewind(plain)
                    self.assertEqual(refused.exception.exitCode, code)

                def busy(fd, request, data):
                    raise OSError(errno.EBUSY, "Device or resource busy")
                fcntl.ioctl = busy            # type: ignore
                with self.assertRaises(TD_Error) as refused:
                    TD_Ioctl.eject(plain)
                self.assertEqual(refused.exception.exitCode, TD_Ioctl.BUSY)
            finally:
                fcntl.ioctl = real
                TD_Ioctl._status, TD_Ioctl.ready = realStatus, realReady
        print("H_IOCTL_HELPER")

    def test_I_whatIsInTheDrive(self) -> None:
        "The answers of MTIOCGET, and that no answer is no reason to refuse anything"
        def drive(**answer) -> TapeDrive:
            base: dict = {"noTape": False, "writeProtect": False, "beginOfTape": True, "online": True, "density": 0x44, "blocksize": 0}
            real = (TD_Ioctl.status, TD_Ioctl.serial)
            Job.Flush()         # the chip of the last drive waits in the queue of "/dev/null", and nobody asks a drive that has orders
            try:
                TD_Ioctl.status = lambda device: {**base, **answer}       # type: ignore
                TD_Ioctl.serial = lambda device: "1210173183"              # type: ignore
                return TapeDrive("/dev/null", "")
            finally:
                TD_Ioctl.status, TD_Ioctl.serial = real                   # type: ignore

        td: TapeDrive = drive()
        self.assertEqual((td.tape.state, td.tape.type.type.name, td.tape.write_protect, td.tape.begin_of_tape, td.serial),
                         (E_Tape.ONLINE, "LTO_3", False, True, "1210173183"))
        self.assertEqual((td.tape.type.native_capacity, td.tape.cartridgeMemory.device), (300 * 10**9, "/dev/null"))
        self.assertEqual((drive(writeProtect=True).tape.state, drive(writeProtect=True).tape.write_protect), (E_Tape.WRITE_PROTECT, True))
        self.assertEqual(drive(noTape=True, online=False).tape.state, E_Tape.NO_TAPE)
        # neither ready nor empty, as measured for 6 s after an eject and for 10 s while a tape is loaded
        loading: TapeDrive = drive(online=False, density=0, beginOfTape=False)
        self.assertEqual(loading.tape.state, E_Tape.NOT_READY)
        loading.refreshTape = lambda: None                                  # type: ignore
        with self.assertRaisesRegex(ValueError, "not ready"):
            loading.requireTape()
        for density, version in ((0x40, "LTO_1"), (0x46, "LTO_4"), (0x58, "LTO_5"), (0x5E, "LTO_8"), (0x60, "LTO_9")):
            self.assertEqual(drive(density=density).tape.type.type.name, version)
        unknown: TapeDrive = drive(density=0x99)                            # a tape, but nobody knows which
        self.assertEqual((unknown.tape.state, unknown.tape.type.type.name, unknown.tape.type.native_capacity), (E_Tape.ONLINE, "UNKNOWN", 0))

        Job.Flush()
        td = TapeDrive("/dev/null", "")                                     # not a tape drive at all: no answer
        self.assertEqual((td.tape.state, td.serial, td.state), (E_Tape.UNKNOWN, "", TD_State.IDLE))
        self.assertTrue(td.error)
        self.assertFalse(td.tape.write_protect)
        print("I_WHAT_IS_IN_THE_DRIVE")

    def test_J_hungDrive(self) -> None:
        "A drive that does not answer does not hang us, and one that is busy keeps what is known"
        import threading, time
        release = threading.Event()
        real = (TD_Ioctl.status, TD_Ioctl.serial, TapeDrive.ASK_TIMEOUT)
        try:
            TapeDrive.ASK_TIMEOUT = 0.1
            TD_Ioctl.serial = lambda device: ""                            # type: ignore
            TD_Ioctl.status = lambda device: release.wait(5)               # type: ignore
            start: float = time.monotonic()
            td: TapeDrive = TapeDrive("/dev/null", "")
            self.assertLess(time.monotonic() - start, 1)
            self.assertEqual(td.tape.state, E_Tape.UNKNOWN)
            self.assertIn("no answer", td.error)

            TD_Ioctl.status = lambda device: {"noTape": False, "writeProtect": False, "beginOfTape": True, "online": True, "density": 0x5E, "blocksize": 0}   # type: ignore
            td.refreshTape()
            def busy(device):
                raise OSError(16, "Device or resource busy")
            TD_Ioctl.status = busy                                         # type: ignore
            td.refreshTape()
            self.assertEqual((td.tape.state, td.tape.type.type.name), (E_Tape.ONLINE, "LTO_8"))
        finally:
            release.set()
            TD_Ioctl.status, TD_Ioctl.serial, TapeDrive.ASK_TIMEOUT = real   # type: ignore
        print("J_HUNG_DRIVE")

    def test_K_ioctlData(self) -> None:
        "What goes into the ioctls: the layout of struct mtget and sg_io_hdr, the commands of the cartridge memory"
        import ctypes
        self.assertEqual(ctypes.sizeof(TD_Ioctl.SG_Header), 88 if ctypes.sizeof(ctypes.c_void_p) == 8 else 64)
        data: bytes = TD_Ioctl.attributeData(["tbkd", "4000", "fingerprint"])
        self.assertEqual(len(data), 4 + 3 * 5 + 32 + 8 + 160)
        self.assertEqual(data[:4], struct.pack(">I", len(data) - 4))
        self.assertEqual(data[4:9], bytes([0x08, 0x01, 1, 0, 32]))
        self.assertEqual(data[9:41], b"tbkd".ljust(32))
        self.assertTrue(data.endswith(b"fingerprint".ljust(160, b"\0")))
        with self.assertRaises(ValueError):
            TD_Ioctl.attributeData(["x" * 33, "4000", "f"])

        calls: list = []
        real = fcntl.ioctl
        def fake(fd, request, argument):
            self.assertEqual(request, TD_Ioctl.SG_IO)
            cdb: bytes = ctypes.string_at(argument.cmdp, argument.cmd_len)
            out: bytes = ctypes.string_at(argument.dxferp, argument.dxfer_len) if argument.dxfer_direction == TD_Ioctl.DXFER_TO_DEV else b""
            calls.append((cdb.hex(), argument.dxfer_direction, argument.dxfer_len, out[:4].hex()))
            if argument.dxfer_direction == TD_Ioctl.DXFER_FROM_DEV:
                answer: bytes = (bytes([1, 0x80, 0, 10]) + b"1210173183") if cdb[0] == 0x12 else struct.pack(">I", 0)
                ctypes.memmove(argument.dxferp, answer, len(answer)); argument.resid = argument.dxfer_len - len(answer)
        with tempfile.TemporaryDirectory() as tmp:
            plain: str = os.path.join(tmp, "x"); open(plain, "wb").close()
            fcntl.ioctl = fake                                    # type: ignore
            try:
                self.assertEqual(TD_Ioctl.serial(plain), "1210173183")
                self.assertEqual(TD_Ioctl.readAttributes(plain), struct.pack(">I", 0))
                TD_Ioctl.writeAttributes(plain, ["tbkd", "4000", "fp"])
                def refused(fd, request, argument):
                    argument.host_status = 5
                fcntl.ioctl = refused                             # type: ignore
                with self.assertRaisesRegex(OSError, "host 0x05"):
                    TD_Ioctl.readAttributes(plain)
            finally:
                fcntl.ioctl = real                                # type: ignore
        self.assertEqual(calls[0], ("12018000fc00", TD_Ioctl.DXFER_FROM_DEV, 252, ""))
        self.assertEqual(calls[1], ("8c000000000000000000000020000000", TD_Ioctl.DXFER_FROM_DEV, 8192, ""))
        self.assertEqual(calls[2][0], "8d000000000000000000%08x0000" % len(data))
        self.assertEqual(calls[2][1:3], (TD_Ioctl.DXFER_TO_DEV, len(data)))
        print("K_IOCTL_DATA")

    def test_E_asdictIsJson(self) -> None:
        import json
        with tempfile.TemporaryDirectory() as tmp:
            td: TapeDrive = self._drive(tmp)
            self.assertEqual(json.loads(str(td))["state"], "IDLE")
            self.assertIn("\n  ", str(td))        # indent=2
        print("E_STR")

    def test_L_pipeFailsIfAnyProgramFails(self) -> None:
        "The exit code of a pipe is that of its last program, unless pipefail: a failing `openssl` must not look like a good write"
        for pipeline, code in (("true | cat", 0), ("false | cat", 1), ("cat /nonexistent | cat", 1)):
            cmd: Command = Job.Run(TapeDrive._pipe(pipeline, -1, {}), 5000)
            self.assertEqual(cmd.exitCode, code, pipeline)
        print("L_PIPEFAIL")


if __name__ == "__main__":
    unittest.main()
