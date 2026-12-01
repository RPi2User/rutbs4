import os
import tempfile

from backend.Folder import Folder
from backend.Checksum import ChecksumType
from backend.Encryption import E_Mode
from backend.Job import Job, JobBusy
from backend.Log import Log, LogEntry
from backend.ReadJob import ReadJob
from backend.TableOfContent import TableOfContent, TOC_Header, TOC_State
from backend.TapeDrive import TapeDrive

class Fingerprint:

    """
    The identity of a tape. `of()` reads it (the leading TOC decides whether a tape is used; a chip that carries a
    fingerprint wins), `format()` writes a BLANK TOC and destroys what was on the tape. See docs/backend/Fingerprint.md.
    """

    @staticmethod
    def of(drive: TapeDrive) -> str:
        "Reads the leading TOC from the tape. `JobBusy` while another job of the host runs: that says nothing about the tape."
        with tempfile.TemporaryDirectory() as target:
            try:
                header: dict = ReadJob(drive, os.path.join(target, "none")).open()
                return TableOfContent.fingerprintOf(drive.tape.cartridgeMemory) or header["fingerprint"]
            except JobBusy:
                raise
            except RuntimeError as ex:      # not read, or what was read is no TOC
                why: str = str(ex)
        Log.get("TAPE").warning(LogEntry("JOB", drive.id, state="REFUSED", details=(why,)))
        raise ValueError(why + ". Change the tape, or format it (this destroys what is on it)")

    @staticmethod
    def format(drive: TapeDrive, tocDir: str = "") -> str:
        drive.requireTape()
        if drive.tape.write_protect:
            raise ValueError("The tape is write protected")
        memory = drive.tape.cartridgeMemory
        Fingerprint._chipRead(memory)
        fingerprint: str = TableOfContent.fingerprintOf(memory)
        if memory.known and not memory.fingerprint:     # an empty chip gets one, to keep
            with Job.lock:      # a job of the host: the tape has no fingerprint yet
                chip: str = memory.format(runlist=Job.NewList(Job.host))
            Job.Wait([chip], 60)
            fingerprint = "" if memory.error else TableOfContent.fingerprintOf(memory)
        if memory.known and not fingerprint:
            Log.get("TAPE").warning(LogEntry("FORMAT", drive.id, details=(
                "the cartridge memory gives no fingerprint, only the TOC gets one",
                memory.error or "it holds: " + repr(memory.fingerprint))))

        header: TOC_Header = TOC_Header(drive, Job.limit, fingerprint)     # random if there is none
        header.state = TOC_State.BLANK
        with tempfile.TemporaryDirectory() as empty:
            toc: TableOfContent = TableOfContent(Folder(empty, ChecksumType.NONE, E_Mode.NONE), header)
        toc.removeEncryption()
        sealed: str = toc.seal()

        def keep() -> None:         # when it is on the tape; a failure is logged by Job and changes nothing
            if tocDir:
                TableOfContent.keep(tocDir, sealed, "leading")
        with Job.lock:      # a list of its own: the chip that said no would abort it
            r: str = Job.NewList(Job.host)
            rewind: str = drive.Rewind(runlist=r)
            written: str = drive.Write(runlist=r, blocksize=TapeDrive.TOC_BLOCK, dependsOn=rewind, then=keep, affects="first TOC")
            Job.Get(written).command.feed(sealed.encode())
            closing: str = drive.Rewind(runlist=r, dependsOn=written, always=True)
            steps = [Job.Get(e) for e in (rewind, written, closing)]
        Job.Wait([closing], 600)
        if not all(step.state.name == "COMPLETED" for step in steps):
            raise RuntimeError("The tape could not be formatted: " + " ".join(steps[1].command.errorLines()))
        return header.fingerprint

    @staticmethod
    def _chipRead(memory) -> None:
        "waits for a read of the chip that is queued"
        if not memory.entry:
            return
        try:
            Job.Wait([memory.entry], 60)
        except LookupError:
            pass        # finished and gone from the registry already
