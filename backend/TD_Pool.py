import json
import os
import re
from typing import Dict, List

from backend.Log import Log, LogEntry
from backend.TapeDrive import TapeDrive

class TD_Pool:

    """
    Finds the tape drives from the `nst` devices; paths with the same wwid are one drive. A drive is never hidden, and
    one that cannot be set up costs only itself. A drive keeps its index in `drives` while the pool lives.
    See docs/backend/TD_Pool.md.
    """

    SYSFS: str = "/sys/class"       # with scsi_tape and, optional, scsi_generic below

    def __init__(self, sysfs: str = SYSFS, dev: str = "/dev", driveClass: type[TapeDrive] = TapeDrive):
        self.sysfs: str = sysfs
        self.dev: str = dev
        self.driveClass: type[TapeDrive] = driveClass       # the tests make fakes
        self.drives: List[TapeDrive | None] = []     # None: the drive of this place is gone
        self.messages: List[str] = []
        self._places: Dict[str, TapeDrive | None] = {}      # by the key of the drive, in the order of `drives`
        self._reported: set = set()     # what could not be set up and is in the log already
        self.gatherDrives()

    @staticmethod
    def _natural(name: str) -> tuple:
        return (len(name), name)        # nst2 before nst10

    def _read(self, device: str, attribute: str) -> str:
        """What the kernel says about a device, `device` is e.g. "scsi_tape/nst0", "" if it says nothing."""
        try:
            with open(os.path.join(self.sysfs, device, "device", attribute)) as f:
                return f.read().strip()
        except OSError:
            return ""

    def _list(self, directory: str) -> List[str]:
        try:
            return sorted(os.listdir(os.path.join(self.sysfs, directory)), key=self._natural)
        except OSError:
            return []

    def _nstDevices(self) -> List[str]:
        names: List[str] = [n for n in self._list("scsi_tape") if re.fullmatch(r"nst\d+", n)]
        if not names:       # no sysfs: what /dev holds
            try:
                names = sorted((n for n in os.listdir(self.dev) if re.fullmatch(r"nst\d+", n)), key=self._natural)
            except OSError:
                pass
        return names

    def scan(self) -> List[dict]:
        self.messages = []
        groups: Dict[str, dict] = {}
        sgOfTapes: set = set()

        for nst in self._nstDevices():
            device: str = "scsi_tape/" + nst
            sg: List[str] = [n for n in self._list(device + "/device/scsi_generic") if re.fullmatch(r"sg\d+", n)]
            sgOfTapes.update(sg)

            path = (os.path.join(self.dev, nst), os.path.join(self.dev, sg[0]) if sg else "")
            name: str = path[0] + (" (" + path[1] + ")" if path[1] else "")
            wwid: str = self._read(device, "wwid")
            vendor: str = self._read(device, "vendor")
            model: str = self._read(device, "model")

            # A drive the kernel made an nst device for is never hidden. If we cannot be sure that two
            # paths are one drive they are listed as two.
            if not wwid:
                self.messages.append("[WARNING] " + name + ": the kernel publishes no wwid, listed as a drive of its own")
                groups[path[0]] = {"key": path[0], "wwid": "", "vendor": vendor, "model": model, "paths": [path]}
                continue

            group = groups.get(wwid)
            if group is not None and (vendor, model) != (group["vendor"], group["model"]):
                self.messages.append("[WARNING] wwid " + wwid + ": " + name + " is " + vendor + " " + model +
                                     " but another path is " + group["vendor"] + " " + group["model"] +
                                     ", listed as a drive of its own")
                groups[wwid + "#" + nst] = {"key": wwid + "#" + nst, "wwid": wwid, "vendor": vendor, "model": model, "paths": [path]}
                continue

            if group is None:
                group = groups.setdefault(wwid, {"key": wwid, "wwid": wwid, "vendor": vendor, "model": model, "paths": []})
            group["paths"].append(path)

        for sg in self._list("scsi_generic"):       # 1 = tape; nothing to write to, so there is no drive to offer
            if sg not in sgOfTapes and self._read("scsi_generic/" + sg, "type") == "1":
                self.messages.append("[ERROR] /dev/" + sg + " is a tape but has no non-rewinding tape device (st driver?)")

        return list(groups.values())

    def gatherDrives(self) -> List[TapeDrive | None]:
        """
        One `TapeDrive` per drive. A drive keeps its place, and so its index: a new one is added at the end, one that
        is gone leaves None until it is back.
        """
        found: Dict[str, dict] = {info["key"]: info for info in self.scan()}
        for index, key in enumerate(self._places):
            if key not in found:
                self._places[key] = None
                self.messages.append("[WARNING] drive " + str(index) + " (" + key + ") is gone, its place stays empty")
        for key, info in found.items():
            drive: TapeDrive | None = self._places.get(key)
            if drive is None or drive.paths != info["paths"]:
                drive = self._setUp(info)
            if drive is not None or key in self._places:        # a drive that was never set up has no place yet
                self._places[key] = drive
        self.drives = list(self._places.values())

        if not self.drives and not self.messages:
            self.messages.append("[INFO] No Drives Found")
        return self.drives

    def _setUp(self, info: dict) -> TapeDrive | None:
        "A new `TapeDrive`, reserved; None if it cannot be set up."
        first = info["paths"][0]
        # whoever starts tbkd owns the drives, nobody else gets in; `release()` gives one back
        try:
            drive: TapeDrive = self.driveClass(path=first[0], generic_path=first[1], paths=info["paths"], wwid=info["wwid"], reserve=True)
        except Exception as ex:     # whatever it is: one drive must not take the host down
            problem: str = "[ERROR] " + first[0] + ": cannot be set up, " + type(ex).__name__ + ": " + str(ex)
            self.messages.append(problem)
            if problem not in self._reported:
                self._reported.add(problem)
                Log.get("TAPE").error(LogEntry("SETUP", first[0], state="FAILED", details=(problem,)), exc_info=True)
            return None
        drive.vendor = drive.vendor or info["vendor"]       # in case the drive was not asked
        drive.model = drive.model or info["model"]
        return drive

    def _asdict(self) -> dict:
        return {"drives": [d._asdict() if d is not None else None for d in self.drives], "messages": self.messages}
    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)
