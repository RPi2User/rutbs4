import json
import os
import re
import tempfile
import unittest

# Module imports
from backend.CartridgeMemory import CartridgeMemory
from backend.Checksum import Checksum, ChecksumType
from backend.Command import Command
from backend.Encryption import E_Mode, Encryption, Key
from backend.File import File
from backend.Folder import Folder
from backend.Job import Job, JobScheduler
from backend.Mount import Mount
from backend.Spool import Spool
from backend.TableOfContent import TableOfContent, TOC_Header
from backend.Tape import Tape
from backend.TapeType import E_TapeType, TapeType
from backend.TD_Pool import TD_Pool
from backend.Version import Version
from tests.fixtures import FakeTapeDrive


class UT_AsDict(unittest.TestCase):

    """_summary_
    The rule: every object has `_asdict()` and `__str__()`, `__str__()` is the JSON of `_asdict()`, the keys are snake_case
    and nothing is wrapped in an envelope. Static classes (`Version`, `Job`) have a static `_asdict()`.
    """

    SNAKE = re.compile(r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$")

    def _keys(self, data, where: str, skip: set) -> None:
        if isinstance(data, dict):
            for key, value in data.items():
                if where not in skip:
                    self.assertRegex(key, self.SNAKE, where)
                self._keys(value, where + "." + key, skip)
        elif isinstance(data, list):
            for item in data:
                self._keys(item, where + "[]", skip)

    def _check(self, name: str, obj, skip: set = set()) -> None:
        data: dict = obj._asdict()
        self.assertIsInstance(data, dict, name)
        self._keys(json.loads(json.dumps(data)), name, skip)       # JSON, and the keys
        if not isinstance(obj, type):
            self.assertEqual(json.loads(str(obj)), json.loads(json.dumps(data)), name)
            self.assertEqual(str(obj), json.dumps(obj._asdict(), indent=2), name)

    def setUp(self) -> None:
        Job.Stop()
        Job.Flush()

    def tearDown(self) -> None:
        Job.Flush()

    def test_A_staticClasses(self) -> None:
        self._check("Version", Version)
        self.assertEqual(Version._asdict(), {"name": "tbkd", "version": "4.0.0", "word": 0x4000})
        entry: str = Job.Add(Command("true"))
        self._check("Job", Job, skip={"Job.entries"})               # the Entries are keyed by their id
        self.assertEqual(Job._asdict()["entries"][entry]["id"], entry)    # an Entry is not wrapped
        self._check("JobScheduler", JobScheduler(100))
        print(".A_STATIC")

    def test_B_theObjects(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path: str = os.path.join(tmp, "a.txt")
            with open(path, "w") as f:
                f.write("data")
            td: FakeTapeDrive = FakeTapeDrive(os.path.join(tmp, "tape"), "", tape=Tape(TapeType.of(E_TapeType.LTO_3)))
            folder: Folder = Folder(tmp, ChecksumType.SHA256, E_Mode.AES256CBC)
            file: File = File(1, path, tmp)

            for name, obj in {
                "Command": Command("true"),
                "Key": Key(),
                "Encryption": Encryption(Key()),
                "Checksum": Checksum(path),
                "FilePath": file.path,
                "File": file,
                "Folder": folder,
                "Tape": Tape(TapeType.of(E_TapeType.LTO_8)),
                "TapeType": TapeType.of(E_TapeType.LTO_8),
                "CartridgeMemory": CartridgeMemory(),
                "TapeDrive": td,
                "TD_Pool": TD_Pool(os.path.join(tmp, "sysfs")),
                "TOC_Header": TOC_Header(td, 2),
                "TableOfContent": TableOfContent(folder, TOC_Header(td, 2)),
                "Entry": Job.Get(Job.Add(Command("true"))),
            }.items():
                self._check(name, obj)
        print("B_OBJECTS")

    def test_C_mountAndSpool(self) -> None:
        mount: str = os.environ.get("TBKD_TEST_MOUNT", "/dev/shm")
        if not os.path.ismount(mount):
            self.skipTest(mount + " is not a mount")
        self._check("Mount", Mount.of(mount))
        spool: Spool = Spool(mount, "ut-asdict")
        self._check("Spool", spool)                                  # used to fail: the Mount was no JSON
        self.assertEqual(spool._asdict()["mount"]["mountpoint"], mount)
        print("C_MOUNT_SPOOL")

if __name__ == '__main__':
    unittest.main()
