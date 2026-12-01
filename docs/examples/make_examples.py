"""Makes toc_sealed.json and toc_opened.json with the current code. Run from the repository root:
python3 docs/examples/make_examples.py docs/examples"""
import json
import os
import re
import sys
import tempfile

sys.path.insert(0, os.getcwd())
import tests  # noqa: F401  (silences the log)
from tests.fixtures import FakeTapeDrive, raw
from backend.Checksum import ChecksumType
from backend.Encryption import E_Mode
from backend.Folder import Folder
from backend.Job import Job
from backend.TableOfContent import TableOfContent, TOC_Header, TOC_State
from backend.Tape import Tape
from backend.TapeType import TapeType, E_TapeType

PASSPHRASE = "example passphrase"

out = sys.argv[1]
root = tempfile.mkdtemp()
src = os.path.join(root, "in")
raw(os.path.join(src, "file-1.bin"), 3 * 1024 * 1024, 1)
raw(os.path.join(src, "dir-a", "file-2.bin"), 1024 * 1024, 2)
dev = os.path.join(root, "nst0")
open(dev, "w").close()

drive = FakeTapeDrive(dev, tape=Tape(TapeType.of(E_TapeType.LTO_8)))
drive.vendor, drive.model, drive.serial = "IBM", "ULT3580-HH8", "0000000000"
folder = Folder(src, ChecksumType.SHA256, E_Mode.AES256CBC)
Job.Wait([f.Validate() for f in folder.files])

header = TOC_Header(drive, 4, "1f5585a4-95d6-4304-bd04-df67d5553521")
header.hostname = "backup-host"
header.timeStamp = "2026-12-01T10:00:00"
header.state = TOC_State.COMPLETE
trailing = TableOfContent(folder, header).seal(PASSPHRASE)
opened = json.dumps(TableOfContent.open(trailing, PASSPHRASE), indent=2)


def clean(text: str) -> str:
    "placeholders for what belongs to the machine that made the example"
    text = text.replace(src, "/data/in").replace(root, "/tmp")
    text = re.sub(r"/proc/\d+/", "/proc/12345/", text)
    return re.sub(r"\"pid\": \d+", "\"pid\": 12345", text)


for name, text in (("toc_sealed.json", trailing), ("toc_opened.json", opened)):
    with open(os.path.join(out, name), "w") as f:
        f.write(clean(text) + "\n")
