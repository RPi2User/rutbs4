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
    2026-12-01). The cartridge memory is the memory of that fingerprint: **both must hold the same one**, else the TOC was not
    made properly. Otherwise the operator changes the tape or formats it. A chip that cannot be read cannot be compared.
    **The fingerprint is never made by a write**: only an explicit `format()` creates or changes it (decided 2026-11-29).

    | `Fingerprint.`  | Description                                                                              |
    |-----------------|------------------------------------------------------------------------------------------|
    | `of(drive)`     | The fingerprint of the leading TOC, `ValueError` with the reason if the tape cannot be used |
    | `format(drive)` | A NEW fingerprint, for good: into the chip and into a `BLANK` TOC at the begin of the tape |

    `format()` writes a TOC with state `BLANK` and no files at the begin of the tape: **that destroys what was on it** (a write
    does the same). A chip that can be read has to take the new fingerprint first, else nothing is written to the tape. The block
    size benchmark destroys the leading TOC: such a tape has to be formatted again afterwards.
    """

    @staticmethod
    def of(drive: TapeDrive) -> str:
        "Reads the leading TOC from the tape. `JobBusy` while another job of the host runs: that says nothing about the tape."
        with tempfile.TemporaryDirectory() as target:
            try:
                return ReadJob(drive, os.path.join(target, "none")).open()["fingerprint"]
            except JobBusy:
                raise
            except RuntimeError as ex:      # not read, what was read is no TOC, or not the one of this cartridge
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
        readable: bool = memory.known
        before: str = memory.fingerprint
        with Job.lock:      # a format is a job of the host: the tape has no fingerprint yet, or loses it
            chip: str = memory.format(runlist=Job.NewList(Job.host))
        Job.Wait([chip], 60)
        taken: bool = not memory.error and memory.fingerprint not in ("", before)
        if readable and not taken:      # TOC and chip would differ
            raise RuntimeError("The cartridge memory did not take the new fingerprint, nothing was written to the tape. " + memory.error)

        header: TOC_Header = TOC_Header(drive, Job.limit, memory.fingerprint if taken else "")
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
