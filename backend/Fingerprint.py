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
    #### === Fingerprint ======================================================

    The identity of a tape. **A tape is only used, to read or to write, if its leading TOC was read cleanly** (decided
    2026-12-01): that, and nothing about the chip, decides whether it can be used. Otherwise the operator changes the tape or
    formats it. The cartridge memory is optional: **if it carries a fingerprint, that is the one the cartridge keeps**, every
    TOC written from then on gets it. A random one is made only by a `format()` that finds none there.

    | `Fingerprint.`  | Description                                                                                   |
    |-----------------|-----------------------------------------------------------------------------------------------|
    | `of(drive)`     | The fingerprint a write puts on the tape, `ValueError` with the reason if the tape cannot be used |
    | `format(drive)` | A `BLANK` TOC at the begin of the tape, with the fingerprint of the chip or a new one             |

    `of()` is that of the chip, without one that of the leading TOC; they differ if the tape was formatted where the chip could
    not be read, the next write corrects it. `format()` writes a TOC with state `BLANK` and no files at the begin of the tape:
    **that destroys what was on it** (a write does the same). An empty chip gets the new fingerprint; a chip that holds something
    is never overwritten, and one that does not take it stops nothing. The block size benchmark destroys the leading TOC: such a
    tape has to be formatted again afterwards.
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
