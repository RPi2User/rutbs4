import os
import tempfile

from backend.Folder import Folder
from backend.Checksum import ChecksumType
from backend.Encryption import E_Mode
from backend.Job import Job
from backend.ReadJob import ReadJob
from backend.TableOfContent import TableOfContent, TOC_Header, TOC_State
from backend.TapeDrive import TapeDrive

class Fingerprint:

    """
    #### === Fingerprint ======================================================

    The identity of a tape. **It is never made by a write**: the known one is used again and again, and only an explicit
    `format()` creates or changes it (decided 2026-11-29).

    | `Fingerprint.`          | Description                                                                 |
    |-------------------------|-----------------------------------------------------------------------------|
    | `of(drive)` | The fingerprint of the tape: its cartridge memory, else its first TOC. `""` if it has none |
    | `format(drive)` | A NEW fingerprint, for good: into the cartridge memory, or, if the chip does not take it, into a TOC at the begin of the tape |

    A tape without a usable chip carries its fingerprint only in its first TOC. `format()` then writes a TOC with state `FORMATTED`
    and no files at the begin of the tape: **that destroys what was on it** (a write does the same). The block size benchmark
    destroys the first TOC as well: such a tape has to be formatted again afterwards.
    """

    @staticmethod
    def of(drive: TapeDrive) -> str:
        drive.requireTape()
        memory = drive.tape.cartridgeMemory
        Fingerprint._chipRead(memory)
        if memory.fingerprint:
            return memory.fingerprint
        with tempfile.TemporaryDirectory() as target:
            try:
                return ReadJob(drive, os.path.join(target, "none")).open()["fingerprint"]
            except RuntimeError:        # the first tape file is no TOC (an empty tape, or a tape of somebody else)
                return ""

    @staticmethod
    def format(drive: TapeDrive, tocDir: str = "") -> str:
        drive.requireTape()
        if drive.tape.write_protect:
            raise ValueError("The tape is write protected")
        memory = drive.tape.cartridgeMemory
        Fingerprint._chipRead(memory)
        with Job.lock:      # a format is a job of the host: the tape has no fingerprint yet, or loses it
            chip: str = memory.format(runlist=Job.NewList(Job.host))
        Job.Wait([chip], 60)
        if not memory.error and memory.fingerprint:
            return memory.fingerprint

        # no chip: the identity goes into the first TOC
        header: TOC_Header = TOC_Header(drive, Job.limit)
        header.state = TOC_State.FORMATTED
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
