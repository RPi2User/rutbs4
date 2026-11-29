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
    | `of(drive, spoolMount)` | The fingerprint of the tape: its cartridge memory, else its first TOC. `""` if it has none |
    | `format(drive, spoolMount)` | A NEW fingerprint, for good: into the cartridge memory, or, if the chip does not take it, into a TOC at the begin of the tape |

    A tape without a usable chip carries its fingerprint only in its first TOC. `format()` then writes a TOC with state `FORMATTED`
    and no files at the begin of the tape: **that destroys what was on it** (a write does the same). The block size benchmark
    destroys the first TOC as well: such a tape has to be formatted again afterwards.
    """

    @staticmethod
    def of(drive: TapeDrive, spoolMount: str) -> str:
        drive.requireTape()
        memory = drive.tape.cartridgeMemory
        if memory.entry:
            Job.Wait([memory.entry], 60)
        if memory.fingerprint:
            return memory.fingerprint
        with tempfile.TemporaryDirectory() as target:
            try:
                return ReadJob(drive, os.path.join(target, "none"), spoolMount).open()["fingerprint"]
            except RuntimeError:        # the first tape file is no TOC (an empty tape, or a tape of somebody else)
                return ""

    @staticmethod
    def format(drive: TapeDrive, spoolMount: str) -> str:
        drive.requireTape()
        if drive.tape.write_protect:
            raise ValueError("The tape is write protected")
        memory = drive.tape.cartridgeMemory
        if memory.entry:
            Job.Wait([memory.entry], 60)
        Job.Wait([memory.format()], 60)
        if not memory.error and memory.fingerprint:
            return memory.fingerprint

        # no chip: the identity goes into the first TOC
        from backend.Spool import Spool
        header: TOC_Header = TOC_Header(drive, Job.limit)
        header.state = TOC_State.FORMATTED
        spool: Spool = Spool(spoolMount, header.fingerprint)
        spool.create()
        try:
            with tempfile.TemporaryDirectory() as empty:
                toc: TableOfContent = TableOfContent(Folder(empty, ChecksumType.NONE, E_Mode.NONE), header)
                toc.removeEncryption()
                path: str = os.path.join(spool.path, "toc_format.json")
                with open(path, "w") as f:
                    f.write(toc.seal())
            rewind: str = drive.Rewind()
            written: str = drive.Write(path, blocksize=TapeDrive.TOC_BLOCK, dependsOn=rewind)
            closing: str = drive.Rewind(dependsOn=written, always=True)
            Job.Wait([closing], 600)
            if not all(Job.Get(e).state.name == "COMPLETED" for e in (rewind, written, closing)):
                raise RuntimeError("The tape could not be formatted: " + " ".join(Job.Get(written).command.stderr))
        finally:
            spool.remove()
        return header.fingerprint
