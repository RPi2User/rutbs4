import os
import shutil
import tempfile
import unittest

# Module imports
from backend.Mount import Mount
from backend.Spool import Spool


class UT_Spool(unittest.TestCase):

    """_summary_
    Tests A:
        - A:  Mount.of() and Mount.list() find the mount
        - B:  Spool is created on the mount, with the expected name and mode, and removed again
        - C:  Only mount points are accepted, a spool is never shared
    Depdencies:
    - a mount point: /dev/shm, or TBKD_TEST_MOUNT=<mount point>
    - findmnt
    """

    MOUNT: str = os.environ.get("TBKD_TEST_MOUNT", "/dev/shm")

    def setUp(self) -> None:
        if not os.path.ismount(self.MOUNT):
            self.skipTest(self.MOUNT + " is not a mount")
        self.directory: str = tempfile.mkdtemp(prefix="tbkd-ut-", dir=self.MOUNT)    # a directory on the mount, not a mount point
        self.addCleanup(shutil.rmtree, self.directory, True)

    def test_A_mountIsRecognised(self) -> None:
        mount: Mount = Mount.of(self.MOUNT)     # type: ignore
        self.assertEqual(mount.mountpoint, self.MOUNT)
        self.assertGreater(mount.size, 0)
        self.assertGreater(mount.avail, 0)

        # a path below the mount belongs to the same mount
        self.assertEqual(Mount.of(self.directory).mountpoint, self.MOUNT)    # type: ignore
        self.assertIsNone(Mount.of(self.MOUNT + "/does/not/exist"))
        self.assertIn(self.MOUNT, [m.mountpoint for m in Mount.list()])

    def test_B_createAndRemove(self) -> None:
        spool: Spool = Spool(self.MOUNT, "ut-spool", epoch=1234)
        self.assertEqual(spool.path, os.path.join(self.MOUNT, "tbkd-spool/1234_ut-spool"))
        self.assertEqual(spool.file(7), os.path.join(self.MOUNT, "tbkd-spool/1234_ut-spool/0007.crypt"))

        try:
            spool.create()
            self.assertTrue(os.path.isdir(spool.path))
            self.assertEqual(os.stat(spool.path).st_mode & 0o777, 0o700)

            with open(spool.file(1), "w") as f:
                f.write("x")
        finally:
            spool.remove()

        self.assertFalse(os.path.exists(spool.path))
        self.assertFalse(os.path.exists(os.path.join(self.MOUNT, Spool.DIR)))   # leaves nothing behind

    def test_C_rejects(self) -> None:
        with self.assertRaises(ValueError):
            Spool(self.directory, "ut-spool")   # a directory, not a mount point

        spool: Spool = Spool(self.MOUNT, "ut-spool-twice", epoch=1)
        try:
            spool.create()
            with self.assertRaises(FileExistsError):
                spool.create()
        finally:
            spool.remove()

        spool.path = self.directory
        with self.assertRaises(ValueError):
            spool.remove()      # refuses to delete anything that is not a spool


    def test_C_removedWhenTheProgramEnds(self) -> None:
        "Ctrl+C or SIGTERM must not leave the spool behind: a queued closing step does not run any more"
        import signal
        import subprocess
        import sys
        code: str = ("import sys, time\nfrom backend.Job import Job\nfrom backend.Spool import Spool\nJob.KillAtExit()\n"
                     "s = Spool(sys.argv[1], 'ut-exit')\nprint(s.create(), flush=True)\ntime.sleep(60)\n")
        for number in (signal.SIGINT, signal.SIGTERM):
            child = subprocess.Popen([sys.executable, "-c", code, self.MOUNT], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                     cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            path: str = child.stdout.readline().strip()     # type: ignore
            self.assertTrue(os.path.isdir(path), number.name)
            child.send_signal(number)
            child.wait(timeout=10)
            self.assertFalse(os.path.exists(path), number.name + ": the spool is still there")
        print("C_REMOVED_AT_EXIT")

if __name__ == "__main__":
    unittest.main()
