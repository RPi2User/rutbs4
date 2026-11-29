import atexit
import json
import os
import shutil
import time

from backend.Mount import Mount

class Spool:

    """
    The spool directory of one job: `<mount>/tbkd-spool/<epoch>_<fingerprint>/`.
    It holds the encrypted files until the drive has taken them, named after their tape
    file number (`0001.crypt`) because two files in different directories may share a name.

    | `Spool.`           | Description                                                  |
    |--------------------|--------------------------------------------------------------|
    | `Spool(mountpoint, fingerprint)` | `mountpoint` must be a mount point, not just a directory |
    | `create()`         | Makes the directory (mode 0700) and returns its path         |
    | `file(id)`         | Path of the encrypted file with this tape file number        |
    | `remove()`         | Deletes the directory with everything in it (and `tbkd-spool` if empty) |

    The spool is removed when the program ends, however it ends (Ctrl+C, SIGTERM, an exception): a queued closing step would never run then.
    """

    DIR: str = "tbkd-spool"

    def __init__(self, mountpoint: str, fingerprint: str, epoch: int = 0):
        mount: Mount | None = Mount.of(mountpoint) # TODO We are the backend, under which scenario is typeOf(mount) == None?
        if mount is None or os.path.realpath(mountpoint) != mount.mountpoint:
            raise ValueError("'" + mountpoint + "' is not a mount point")

        self.fingerprint = fingerprint
        self.mount: Mount = mount
        self.path: str = os.path.join(mountpoint, self.DIR, str(epoch or int(time.time())) + "_" + self.fingerprint)

    def create(self) -> str:
        os.makedirs(self.path, mode=0o700)      # exists already -> FileExistsError, a spool is never shared
        atexit.register(self.remove)
        return self.path

    def file(self, id: int) -> str:
        return os.path.join(self.path, f"{id:04d}.crypt")

    def remove(self) -> None:
        if os.path.basename(os.path.dirname(self.path)) != self.DIR:    # never delete anything else
            raise ValueError("Not a spool directory: " + self.path)
        atexit.unregister(self.remove)
        shutil.rmtree(self.path, ignore_errors=True)
        try:
            os.rmdir(os.path.dirname(self.path))    # the tbkd-spool directory, if no other job uses it
        except OSError:
            pass

    def _asdict(self) -> dict:
        return {
            "spool" : self.fingerprint,
            "path" : self.path,
            "mount" : self.mount._asdict()
        }

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent = 2)
