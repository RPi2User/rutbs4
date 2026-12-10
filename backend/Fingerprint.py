import os
import tempfile

from backend.FormatJob import FormatJob
from backend.Job import JobBusy
from backend.Log import Log, LogEntry
from backend.ReadJob import ReadJob
from backend.TapeDrive import TapeDrive

class Fingerprint:

    """
    The identity of a tape. `of()` reads it (the leading TOC decides whether a tape is used; a chip that carries a
    fingerprint wins), `format()` writes a BLANK TOC and destroys what was on the tape: a FormatJob, waited for. See
    docs/backend/Fingerprint.md.
    """

    @staticmethod
    def of(drive: TapeDrive) -> str:
        "Reads the leading TOC from the tape. `JobBusy` while another look of the drive runs: that says nothing about the tape."
        with tempfile.TemporaryDirectory() as target:
            try:
                job: ReadJob = ReadJob(drive, os.path.join(target, "none"))
                job.open()
                return job.fingerprint
            except JobBusy:
                raise
            except RuntimeError as ex:      # not read, or what was read is no TOC
                why: str = str(ex)
        Log.get("TAPE").warning(LogEntry("JOB", drive.id, state="REFUSED", details=(why,)))
        raise ValueError(why + ". Change the tape, or format it (this destroys what is on it)")

    @staticmethod
    def format(drive: TapeDrive, tocDir: str = "") -> str:
        "The format, waited for (FormatJob): the fingerprint. ValueError without a usable tape, RuntimeError if it failed."
        job: FormatJob = FormatJob(drive, tocDir)
        job.queue()
        job.wait()
        if job.state != "COMPLETED":
            raise RuntimeError("The tape could not be formatted: " + " ".join(job._asdict()["messages"]))
        return job.fingerprint

