import json
import threading
import unittest

# Module imports
from backend.CallCommand import CallCommand
from backend.Job import EntryState, Job


class Refused(OSError):
    exitCode: int = 11


class UT_CallCommand(unittest.TestCase):

    """_summary_
    Tests A: a function is a Command for Job
        - A: the result, the exit code, the text of the call
        - B: an exception is stderr and exit code 1, or the exitCode of the exception
        - C: Job.Add() runs it in the queue and in the order of the drive
        - D: an urgent call that does not return is given up (KILLED), the thread ends later
        - E: one object, one run, reset() makes it startable again
        - F: JSON
    """

    def setUp(self) -> None:
        Job.Stop()
        Job.Flush()

    def tearDown(self) -> None:
        Job.Flush()

    def test_A_result(self) -> None:
        c: CallCommand = CallCommand(max, 3, 7)
        self.assertEqual((c.cmd, c.running, c.didRun), ("max(3, 7)", False, False))
        Job.Run(c)
        self.assertEqual((c.result, c.exitCode, c.running, c.didRun, c.stderr), (7, 0, False, True, []))
        print(".A_RESULT")

    def test_B_failure(self) -> None:
        def broken(device: str) -> None:
            raise Refused("refused " + device)
        c: CallCommand = Job.Run(CallCommand(broken, "/dev/nst0"))  # type: ignore
        self.assertEqual((c.exitCode, c.stderr), (11, ["refused /dev/nst0"]))
        d: CallCommand = Job.Run(CallCommand(int, "x"))             # type: ignore
        self.assertEqual(d.exitCode, 1)
        self.assertIn("invalid literal", d.stderr[0])
        print("B_FAILURE")

    def test_C_queue(self) -> None:
        order: list = []
        a: str = Job.Add(CallCommand(order.append, "a"), tape="drive")
        b: str = Job.Add(CallCommand(order.append, "b"), tape="drive")
        bad: str = Job.Add(CallCommand(int, "x"), runlist="r")
        self.assertTrue(Job.Wait([a, b, bad], 10))
        self.assertEqual(order, ["a", "b"])
        self.assertEqual([Job.Get(e).state for e in (a, b, bad)], [EntryState.COMPLETED, EntryState.COMPLETED, EntryState.FAILED])
        print("C_QUEUE")

    def test_D_givenUp(self) -> None:
        release: threading.Event = threading.Event()
        c: CallCommand = CallCommand(release.wait, 5)
        try:
            entry: str = Job.Add(c, urgent=True, deadlineMs=100)
            while Job.Get(entry).state not in Job.FINISHED:
                pass
            self.assertEqual(Job.Get(entry).state, EntryState.KILLED)
            self.assertTrue(c.running)                              # it cannot be interrupted
            self.assertTrue(c.killed and c.signalled)
            self.assertTrue(any("cannot be interrupted" in m for m in c.status_msg))
        finally:
            release.set()
        c._thread.join(2)                                           # type: ignore
        c.status()
        self.assertEqual((c.running, c.exitCode), (False, 0))
        print("D_GIVEN_UP")

    def test_E_oneRun(self) -> None:
        c: CallCommand = CallCommand(len, "abc")
        Job.Run(c)
        with self.assertRaises(ValueError):
            Job.Add(c)                                              # the same object twice
        Job.Flush()
        c.reset()
        self.assertEqual((c.didRun, c.result, c.exitCode), (False, None, -1))
        Job.Run(c)
        self.assertEqual(c.result, 3)
        print("E_ONE_RUN")

    def test_G_progress(self) -> None:
        "A call has no bytes to count: its progress is the time of the expected time, 1 when it returned"
        import threading, time
        go = threading.Event()
        c: CallCommand = CallCommand(go.wait, 5)
        c.expected_ms = 1000
        self.assertEqual(c.progress(), 0.0)
        Job.Add(c); Job.Refresh(); time.sleep(0.3)
        self.assertTrue(0.1 < c.progress() < 0.99, c.progress())
        go.set()
        self.assertTrue(Job.Wait([Job.Add(CallCommand(lambda: None))], 5))
        end: float = time.time() + 5
        while c.running and time.time() < end:
            Job.Refresh(); time.sleep(0.02)
        self.assertEqual(c.progress(), 1.0)
        self.assertEqual(CallCommand(lambda: None).progress(), 0.0)
        self.assertEqual(c._asdict()["progress"], 1.0)
        print("G_PROGRESS")

    def test_F_json(self) -> None:
        c: CallCommand = Job.Run(CallCommand(len, "abc"))           # type: ignore
        data: dict = json.loads(str(c))
        self.assertEqual((data["cmd"], data["exit_code"], data["running"]), ("len('abc')", 0, False))
        print("F_JSON")


if __name__ == '__main__':
    unittest.main()
