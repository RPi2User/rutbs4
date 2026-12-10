import json
import uuid
from typing import Any, Dict, List

from backend.CallCommand import CallCommand
from backend.TD_Ioctl import TD_Ioctl
from backend.Job import Job
from backend.Version import Version

class CartridgeMemory:

    """
    The chip in the cartridge (MAM): attributes 0x0801 name, 0x0802 version, 0x0803 fingerprint. Optional; reading
    and writing are steps of the drive's queue, the fields follow a finished step. See docs/backend/CartridgeMemory.md.
    """

    ID_NAME: int = 0x0801
    ID_VERSION: int = 0x0802
    ID_LABEL: int = 0x0803
    APP_NAME: str = Version.NAME

    def __init__(self, device: str = "", drive: str = "", ioctl: Any = TD_Ioctl) -> None:
        self.device: str = device               # non-rewinding device of the drive, e.g. /dev/nst0
        self.drive: str = drive or device       # TapeDrive.id, the queue of the drive
        self.ioctl: Any = ioctl                # what answers: TD_Ioctl, the tests hand in a fake
        self.cmd: CallCommand | None = None
        self.entry: str = ""
        self._appName: str = ""
        self._version: str = ""
        self._fingerprint: str = ""
        self._error: str = ""
        self._known: bool = False
        self._pending: str = ""                 # the step that runs: "READ", "WRITE" or "" if none

# --- PUBLIC FUNCTIONS ----------------------------------------------------------------------------

    @property
    def appName(self) -> str:
        self._refresh()
        return self._appName

    @property
    def version(self) -> str:
        self._refresh()
        return self._version

    @property
    def fingerprint(self) -> str:
        self._refresh()
        return self._fingerprint

    @property
    def error(self) -> str:
        self._refresh()
        return self._error

    @property
    def known(self) -> bool:
        self._refresh()
        return self._known

    def _add(self, call: CallCommand, pending: str, runlist: str = "") -> str:
        self._refresh()
        if self._pending:
            raise RuntimeError("ERROR: A step on the cartridge memory is still running")
        if not self.device:
            raise ValueError("ERROR: No device for the cartridge memory")
        self.cmd = call
        self.entry = Job.Add(self.cmd, tape=self.drive, runlist=runlist, action=pending + "_ATTRIBUTES", affects=self.drive)
        self._pending = pending
        return self.entry

    def read(self) -> str:
        """Queues the reading, returns the entry id. The fields follow when it succeeded."""
        return self._add(CallCommand(self.ioctl.readAttributes, self.device), "READ")

    def format(self, runlist: str = "", fingerprint: str = "") -> str:
        """
        Writes `fingerprint`, or a new one. Queues the writing and the reading back, returns the entry id; the fields are
        what the chip says.
        """
        values: List[str] = [self.APP_NAME, "%04x" % Version.word(), fingerprint or str(uuid.uuid4())]

        def writeAndRead(device: str) -> bytes:
            self.ioctl.writeAttributes(device, values)
            return self.ioctl.readAttributes(device)

        return self._add(CallCommand(writeAndRead, self.device), "WRITE", runlist)

    @staticmethod
    def parse(data: bytes) -> Dict[int, str]:
        """The answer of READ ATTRIBUTE: the ASCII and text attributes by id, without padding."""
        if len(data) < 4:
            raise ValueError("no answer")
        end: int = 4 + int.from_bytes(data[:4], "big")
        if end > len(data):
            raise ValueError("answer is cut off")

        out: Dict[int, str] = {}
        pos: int = 4
        while pos < end:
            if pos + 5 > end or pos + 5 + int.from_bytes(data[pos + 3:pos + 5], "big") > end:
                raise ValueError("attribute is cut off")
            attrId: int = int.from_bytes(data[pos:pos + 2], "big")
            fmt: int = data[pos + 2] & 0x3
            size: int = int.from_bytes(data[pos + 3:pos + 5], "big")
            if fmt in (1, 2):
                out[attrId] = bytes(data[pos + 5:pos + 5 + size]).decode("utf-8", errors="replace").rstrip(" \0")
            pos += 5 + size
        return out

# --- PRIVATE FUNCTIONS ---------------------------------------------------------------------------

    def _refresh(self) -> None:
        """Takes over a finished step; a running one changes nothing yet."""
        if not self._pending or self.cmd is None:
            return
        try:
            if Job.Get(self.entry).state not in Job.FINISHED:
                return
        except LookupError:
            pass        # dropped from the registry, the Command itself knows the result
        self.cmd.status()
        if self.cmd.running:
            return
        step: str = self._pending
        self._pending = ""
        if not self.cmd.didRun or self.cmd.exitCode != 0:
            self._error = step + " ATTRIBUTE failed: " + " ".join(self.cmd.status_msg + self.cmd.stderr)
            if step == "READ":
                self._appName = self._version = self._fingerprint = ""
                self._known = False
        else:
            self._takeOver()

    def _takeOver(self) -> None:
        self._appName = self._version = self._fingerprint = ""
        self._known = False
        try:
            attributes: Dict[int, str] = self.parse(self.cmd.result)      # type: ignore
        except ValueError as ex:
            self._error = "READ ATTRIBUTE answer not readable: " + str(ex)
            return

        self._error = ""
        self._known = True
        self._appName = attributes.get(self.ID_NAME, "")
        self._fingerprint = attributes.get(self.ID_LABEL, "")
        word: str = attributes.get(self.ID_VERSION, "")
        try:
            self._version = Version.fromWord(int(word, 16)) if word else ""
        except ValueError:
            self._version = word            # not written by us, show it as it is

    def _asdict(self) -> dict:
        return {
            "app_name": self.appName,
            "version": self.version,
            "fingerprint": self.fingerprint,
            "error": self.error,
        }

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)
