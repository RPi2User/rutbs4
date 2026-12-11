import io
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
from time import sleep, time
from unittest import mock

# Module imports
from backend.ErrorArchive import ErrorArchive
from backend.CallCommand import CallCommand
from backend.Job import Job, JobBusy, JobState, JobStop, Entry, EntryState
from backend.Command import Command
from backend.Log import Log


class UT_Job(unittest.TestCase):

    AA_ADD: str = "echo add"
    AB_DEP: str = "echo dep"
    AD_FAIL: str = "false"
    AE_SLEEP: str = "sleep 0.5"
    AG_WORK: str = "sleep 0.2"

    """_summary_
    Tests A:
        - AA-AB: Core structure (Add, Get, Registry, Flush, dependencies)
        - AC-AD: Dependency chains (order, failure propagation)
        - AE-AF: Scheduling (tape priority, one Entry per drive)
        - AG-AH: Flush(killRunning=False) and the JobScheduler thread
        - AI-AJ: Tape order, abort of a runlist
        - AR: Entry.drive, Registry(drive=), Flush(drive=)
        - AM-AP: Urgent Entries (system commands): own list, no slot, deadline, from a prepare hook
        - BA-BE: callers: results live until the next list, recycling, the error archive

    Most tests call Job.Refresh() by hand, this keeps them deterministic.
    Depdencies:
    - sh, echo, sleep, false
    """

    def setUp(self) -> None:
        Job.Stop()
        Job.Flush()
        Job.limit = Job.DEFAULT_THREADLIMIT

    def tearDown(self) -> None:
        Job.Stop()
        Job.Flush()

    def _refreshUntilDone(self, timeoutSec: float = 5) -> None:
        end: float = time() + timeoutSec
        while any(e.state not in Job.FINISHED for e in Job.queue):
            if time() > end:
                self.fail("[FAIL] Timeout, queue did not finish: " + str(Job.Registry()))
            Job.Refresh()
            sleep(.01)

    def test_AA_Add(self) -> None:
        """
        Job should be correctly initialized for appending stuff :3
        """
        self.assertIsInstance(Job.DEFAULT_THREADLIMIT, int)
        self.assertGreater(Job.limit, 0)
        self.assertEqual(Job.state, JobState.EMPTY)

        c1: Command = Command(self.AA_ADD)
        p1: str = Job.Add(c1)
        p2: str = Job.Add(Command(self.AA_ADD))

        self.assertNotEqual(p1, "")
        self.assertNotEqual(p1, p2)
        self.assertEqual(Job.Get(p1).state, EntryState.READY4EXEC)
        self.assertEqual(Job.state, JobState.IDLE)

        with self.assertRaises(LookupError):
            Job.Get("---")
        with self.assertRaises(ValueError):   # the same Command object must not run twice
            Job.Add(c1)

        self.assertEqual(len(Job.Registry()), 2)
        Job.Flush()
        self.assertEqual(len(Job.Registry()), 0)
        self.assertEqual(Job.state, JobState.EMPTY)

        print(".A_ADD")

    def test_AB_DEP1_1(self) -> None:
        """
        This checks a 1:1 dependency: child waits for parent
        """
        parent: str = Job.Add(Command(self.AB_DEP))
        child: str = Job.Add(Command(self.AB_DEP), dependsOn=parent)

        self.assertEqual(Job.Get(child).dependsOn, parent)
        self.assertEqual(Job.Get(parent).state, EntryState.READY4EXEC)
        self.assertEqual(Job.Get(child).state, EntryState.WAITING_FOR_PARENT)

        with self.assertRaises(LookupError):  # parent must exist before the child
            Job.Add(Command(self.AB_DEP), dependsOn="---")

        self._refreshUntilDone()
        self.assertEqual(Job.Get(parent).state, EntryState.COMPLETED)
        self.assertEqual(Job.Get(child).state, EntryState.COMPLETED)
        print("B_DEP_1:1")

    def test_AB_WAITFOR(self) -> None:
        """
        A barrier: the child starts when ALL of its parents are COMPLETED, and fails if one of them fails
        """
        a: str = Job.Add(Command("sleep 0.3"))
        b: str = Job.Add(Command(self.AB_DEP))
        barrier: str = Job.Add(Command(self.AB_DEP), waitFor=[a, b])
        self.assertEqual(Job.Get(barrier).state, EntryState.WAITING_FOR_PARENT)
        with self.assertRaises(LookupError):
            Job.Add(Command(self.AB_DEP), waitFor=[a, "---"])

        self._refreshUntilDone()
        self.assertEqual(Job.Get(barrier).state, EntryState.COMPLETED)

        bad: str = Job.Add(Command("false"))
        good: str = Job.Add(Command(self.AB_DEP))
        child: str = Job.Add(Command(self.AB_DEP), dependsOn=good, waitFor=[bad])
        self._refreshUntilDone()
        self.assertEqual(Job.Get(good).state, EntryState.COMPLETED)
        self.assertEqual(Job.Get(child).state, EntryState.FAILED)

        # A closing step waits for its waitFor to END, good or bad, and then runs
        slow: str = Job.Add(Command("sleep 0.3"))
        closing: str = Job.Add(Command(self.AB_DEP), waitFor=[bad, slow], always=True)
        self.assertEqual(Job.Get(closing).state, EntryState.WAITING_FOR_PARENT)     # slow is not finished
        self._refreshUntilDone()
        self.assertEqual(Job.Get(closing).state, EntryState.COMPLETED)
        # its dependsOn still has to be good
        self.assertEqual(Job.Get(Job.Add(Command(self.AB_DEP), dependsOn=bad, waitFor=[good], always=True)).state, EntryState.FAILED)
        print("B_WAITFOR")

    def test_AC_Chain(self) -> None:
        """
        The 6 steps of a tape write must run strictly in order, even with many CPU slots
        """
        Job.limit = 8
        with tempfile.TemporaryDirectory() as tmp:
            log: str = os.path.join(tmp, "order.txt")
            last: str = ""
            for n in range(1, 7):
                last = Job.Add(Command(f"sh -c 'sleep 0.0{7 - n}; echo {n} >> {log}'"), dependsOn=last)

            self._refreshUntilDone()
            with open(log) as f:
                self.assertEqual(f.read().split(), ["1", "2", "3", "4", "5", "6"])

        print("C_CHAIN")

    def test_AD_Failed(self) -> None:
        """
        If a parent fails, the whole rest of the chain fails and never starts
        """
        a: str = Job.Add(Command(self.AD_FAIL))
        b: str = Job.Add(Command(self.AB_DEP), dependsOn=a)
        c: str = Job.Add(Command(self.AB_DEP), dependsOn=b)

        self._refreshUntilDone()
        self.assertEqual(Job.Get(a).state, EntryState.FAILED)
        self.assertEqual(Job.Get(b).state, EntryState.FAILED)
        self.assertEqual(Job.Get(c).state, EntryState.FAILED)
        self.assertFalse(Job.Get(b).command.didRun)
        self.assertFalse(Job.Get(c).command.didRun)
        print("D_FAILED")

    def test_AE_TapePriority(self) -> None:
        """
        With only one CPU slot, the Entry feeding the tape wins against older work
        """
        Job.limit = 1
        verify: str = Job.Add(Command(self.AE_SLEEP))               # no tape after this one
        encrypt: str = Job.Add(Command(self.AE_SLEEP))
        write: str = Job.Add(Command(self.AE_SLEEP), tape="/dev/nst0", dependsOn=encrypt)

        Job.Refresh()
        self.assertEqual(Job.Get(encrypt).state, EntryState.RUNNING)
        self.assertEqual(Job.Get(verify).state, EntryState.READY4EXEC)
        self.assertEqual(Job.Get(write).state, EntryState.WAITING_FOR_PARENT)
        self.assertEqual(Job.state, JobState.WORKING)

        self._refreshUntilDone()
        print("E_TAPE_PRIO")

    def test_AF_OnePerDrive(self) -> None:
        """
        Tape Entries ignore Job.limit, but only one Entry per drive may run
        """
        Job.limit = 1
        a: str = Job.Add(Command(self.AE_SLEEP), tape="/dev/nst0")
        b: str = Job.Add(Command(self.AE_SLEEP), tape="/dev/nst0")
        c: str = Job.Add(Command(self.AE_SLEEP), tape="/dev/nst1")
        d: str = Job.Add(Command(self.AE_SLEEP))

        Job.Refresh()
        self.assertEqual(Job.Get(a).state, EntryState.RUNNING)
        self.assertEqual(Job.Get(b).state, EntryState.READY4EXEC)
        self.assertEqual(Job.Get(c).state, EntryState.RUNNING)
        self.assertEqual(Job.Get(d).state, EntryState.RUNNING)

        self._refreshUntilDone()
        print("F_ONE_PER_DRIVE")

    def test_AI_TapeOrder(self) -> None:
        """
        A drive writes in the order of Job.Add(), even if a later Entry is ready first
        """
        with tempfile.TemporaryDirectory() as tmp:
            log: str = os.path.join(tmp, "order.txt")
            slow: str = Job.Add(Command("sleep 0.3"))
            Job.Add(Command(f"sh -c 'echo 1 >> {log}'"), tape="/dev/nst0", dependsOn=slow)
            fast: str = Job.Add(Command("sleep 0.05"))
            Job.Add(Command(f"sh -c 'echo 2 >> {log}'"), tape="/dev/nst0", dependsOn=fast)

            self._refreshUntilDone()
            with open(log) as f:
                self.assertEqual(f.read().split(), ["1", "2"])

        print("I_TAPE_ORDER")

    def test_AJ_Runlist(self) -> None:
        """
        One failure aborts its runlist, closing steps still run, other runlists are untouched
        """
        Job.limit = 1   # one after the other, in the order of Add()
        first: str = Job.Add(Command(self.AB_DEP), runlist="r1")
        bad: str = Job.Add(Command(self.AD_FAIL), runlist="r1")
        later: str = Job.Add(Command(self.AB_DEP), runlist="r1")
        closing: str = Job.Add(Command(self.AB_DEP), runlist="r1", always=True)
        other: str = Job.Add(Command(self.AB_DEP), runlist="r2")

        self._refreshUntilDone()
        self.assertEqual(Job.Get(first).state, EntryState.COMPLETED)
        self.assertEqual(Job.Get(bad).state, EntryState.FAILED)
        self.assertEqual(Job.Get(later).state, EntryState.FAILED)
        self.assertFalse(Job.Get(later).command.didRun)
        self.assertEqual(Job.Get(closing).state, EntryState.COMPLETED)
        self.assertEqual(Job.Get(other).state, EntryState.COMPLETED)
        print("J_RUNLIST")

    def test_AG_FlushDone(self) -> None:
        """
        Flush(killRunning=False) removes only finished Entries
        """
        done: str = Job.Add(Command(self.AB_DEP))
        self._refreshUntilDone()

        running: str = Job.Add(Command(self.AE_SLEEP))
        waiting: str = Job.Add(Command(self.AB_DEP), dependsOn=running)
        Job.Refresh()

        Job.Flush(killRunning=False)
        self.assertEqual(set(Job.Registry()), {running, waiting})
        with self.assertRaises(LookupError):
            Job.Get(done)

        self._refreshUntilDone()
        Job.Flush(killRunning=False)
        self.assertEqual(Job.state, JobState.EMPTY)
        print("G_FLUSH_DONE")

    def test_AH_Work(self) -> None:
        """
        The JobScheduler thread finishes a chain on its own, Work() twice spawns one thread
        """
        last: str = ""
        for n in range(3):
            last = Job.Add(Command(self.AG_WORK), dependsOn=last)

        Job.Work(20)
        thread = Job.scheduler
        Job.Work(20)
        self.assertIs(Job.scheduler, thread)

        end: float = time() + 5
        while Job.Get(last).state is not EntryState.COMPLETED:
            self.assertLess(time(), end)
            sleep(.05)

        Job.Stop()
        self.assertIsNone(Job.scheduler)
        print("H_WORK")

    def test_AV_startFails(self) -> None:
        "A Command that cannot be started fails its Entry with the reason; the others go on"
        class NoProcess(Command):
            def start(self):
                raise OSError("Too many open files")
        bad: str = Job.Add(NoProcess("true"))
        good: str = Job.Add(Command("true"))
        self._refreshUntilDone()
        self.assertEqual((Job.Get(bad).state, Job.Get(good).state), (EntryState.FAILED, EntryState.COMPLETED))
        self.assertEqual(Job.Get(bad).error, "OSError: Too many open files")
        print("AV_START_FAILS")

    def test_AW_schedulerSurvives(self) -> None:
        "An exception in Refresh() does not end the scheduler thread: it is kept in `error` and the work goes on"
        real = Job._updateJobState
        calls: list = []

        def broken() -> None:
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("bug in Refresh")
            real()
        Job._updateJobState = staticmethod(broken)      # type: ignore
        try:
            entry: str = Job.Add(Command("true"))
            Job.Work(10)
            end: float = time() + 5
            while Job.Get(entry).state is not EntryState.COMPLETED:
                self.assertLess(time(), end)
                sleep(.02)
            self.assertTrue(Job.scheduler.is_alive())   # type: ignore
            self.assertIn("bug in Refresh", Job.scheduler.error)    # type: ignore
            self.assertIn("bug in Refresh", Job._asdict()["scheduler"]["error"])
        finally:
            Job._updateJobState = real                  # type: ignore
        print("AW_SCHEDULER_SURVIVES")

    def test_AX_deadlineOfQueuedWork(self) -> None:
        "A queued Entry with a deadline is killed when it runs too long: KILLED, its runlist is aborted, the next one on the drive goes on"
        slow: str = Job.Add(Command("sleep 30"), tape="d1", runlist="r", deadlineMs=300)
        after: str = Job.Add(Command("true"), tape="d1")
        child: str = Job.Add(Command("true"), dependsOn=slow, runlist="r")
        unlimited: str = Job.Add(Command("sleep 0.6"), tape="d2")            # no deadline: it may take as long as it likes
        self._refreshUntilDone(10)
        self.assertEqual([Job.Get(i).state for i in (slow, after, child, unlimited)],
                         [EntryState.KILLED, EntryState.COMPLETED, EntryState.FAILED, EntryState.COMPLETED])
        self.assertTrue(Job.Get(slow).command.killed)
        self.assertIn("Deadline of 300 ms", " ".join(Job.Get(slow).command.status_msg))
        self.assertTrue(Job.Failed("r"))
        print("AX_DEADLINE_QUEUED")

    def test_AY_idleDriveIsFedFirst(self) -> None:
        "A drive that waits for its data gets what it needs alone: later work would take the disk away from it. A running drive does not hold anything back"
        Job.limit = 4
        first: str = Job.Add(Command(self.AE_SLEEP))                                 # what the drive waits for
        write: str = Job.Add(Command(self.AE_SLEEP), tape="/dev/nst0", dependsOn=first)
        later: str = Job.Add(Command(self.AE_SLEEP))                                 # checksum of a later file: not needed yet
        other: str = Job.Add(Command(self.AE_SLEEP), tape="/dev/nst1")                # a drive that can start at once is not idle

        Job.Refresh()
        self.assertEqual([Job.Get(i).state for i in (first, write, later, other)],
                         [EntryState.RUNNING, EntryState.WAITING_FOR_PARENT, EntryState.READY4EXEC, EntryState.RUNNING])
        end: float = time() + 5
        while Job.Get(write).state is not EntryState.RUNNING:
            self.assertLess(time(), end)
            Job.Refresh(); sleep(.01)
        self.assertEqual(Job.Get(later).state, EntryState.RUNNING)                  # the drive runs now: everything goes on in parallel
        self._refreshUntilDone()

        # a data stream runs (its size is known): the next write waits, but nothing is held back for it
        stream: str = Job.Add(Command(self.AE_SLEEP, filesize=1000), tape="/dev/nst2")
        feed: str = Job.Add(Command(self.AE_SLEEP))
        write2: str = Job.Add(Command(self.AE_SLEEP), tape="/dev/nst2", dependsOn=feed)
        unrelated: str = Job.Add(Command(self.AE_SLEEP))
        Job.limit = 4
        Job.Refresh()
        self.assertEqual([Job.Get(i).state for i in (stream, feed, unrelated)], [EntryState.RUNNING] * 3)
        self._refreshUntilDone()
        print("AY_IDLE_DRIVE_FED_FIRST")

    def test_AK_prepare(self) -> None:
        """
        prepare() runs right before the Command starts, never before the parent is done.
        A prepare that raises fails the Entry, the Command never ran.
        """
        with tempfile.TemporaryDirectory() as tmp:
            marker: str = os.path.join(tmp, "marker")

            def make() -> None:
                with open(marker, "w") as f:
                    f.write("prepared")

            first: str = Job.Add(Command("sleep 0.2"))
            second: str = Job.Add(Command("cat " + Command.quote(marker)), dependsOn=first, prepare=make)
            Job.Refresh()
            self.assertFalse(os.path.exists(marker))        # the parent is still running

            self._refreshUntilDone()
            self.assertEqual(Job.Get(second).state, EntryState.COMPLETED)
            self.assertEqual(Job.Get(second).command.stdout, ["prepared"])

            def broken() -> None:
                raise OSError("no space left")

            failing: Command = Command("echo never")
            e: str = Job.Add(failing, prepare=broken)
            self._refreshUntilDone()
            self.assertEqual(Job.Get(e).state, EntryState.FAILED)
            self.assertIn("no space left", Job.Get(e).error)
            self.assertFalse(failing.didRun)
        print("K_PREPARE")

    def test_AL_failed(self) -> None:
        """
        Job.Failed(runlist): a failed Entry of the runlist counts, a failed closing step and other runlists do not
        """
        Job.Add(Command(self.AD_FAIL), runlist="a")
        Job.Add(Command(self.AB_DEP), runlist="b")
        self._refreshUntilDone()
        self.assertTrue(Job.Failed("a"))
        self.assertFalse(Job.Failed("b"))

        Job.Flush()
        Job.Add(Command(self.AB_DEP), runlist="c")
        Job.Add(Command(self.AD_FAIL), runlist="c", always=True)
        self._refreshUntilDone()
        self.assertFalse(Job.Failed("c"))
        print("L_FAILED")

    def test_AM_urgent(self) -> None:
        """Add(urgent=True) starts at once, stands alone and lives outside the queue"""
        c: Command = Command(self.AB_DEP)
        e: str = Job.Add(c, urgent=True)
        self.assertTrue(c.didRun)                       # started by the Entry constructor, no Refresh needed
        self.assertEqual(Job.Get(e).urgent, True)
        self.assertEqual(Job.queue, [])
        self.assertEqual(Job.state, JobState.EMPTY)
        self.assertTrue(Job.Wait([e], 5))
        self.assertEqual(Job.Get(e).state, EntryState.COMPLETED)
        self.assertIn(e, Job.Registry())
        self.assertTrue(Job.Registry()[e]["urgent"])

        with self.assertRaises(ValueError):             # same object twice
            Job.Add(c, urgent=True)
        for bad in [{"tape": "/dev/nst0"}, {"dependsOn": e}, {"runlist": "r"}, {"always": True}, {"waitFor": [e]}]:
            with self.assertRaises(ValueError):
                Job.Add(Command(self.AB_DEP), urgent=True, **bad)
        print("M_URGENT")

    def test_AN_urgent_no_slot(self) -> None:
        """An urgent Entry does not wait for the thread limit and does not take a slot"""
        Job.limit = 1
        busy: str = Job.Add(Command("sleep 0.5"))
        Job.Refresh()
        self.assertEqual(Job.Get(busy).state, EntryState.RUNNING)

        beg: float = time()
        c: Command = Job.Run(Command(self.AB_DEP))
        self.assertLess(time() - beg, 0.4)
        self.assertEqual(c.stdout, ["dep"])
        self.assertEqual(Job.Get(busy).state, EntryState.RUNNING)   # the slot was not touched

        waiting: str = Job.Add(Command(self.AB_DEP))
        Job.Refresh()
        self.assertEqual(Job.Get(waiting).state, EntryState.READY4EXEC)    # still no slot for queued work
        print("N_URGENT_NO_SLOT")

    def test_AO_deadline(self) -> None:
        """A late urgent Entry is KILLED (not FAILED), by Run, by Get and by Refresh"""
        c: Command = Job.Run(Command("ping localhost -c 10"), deadlineMs=300)
        self.assertTrue(c.killed)
        self.assertFalse(c.running)

        e: str = Job.Add(Command("ping localhost -c 10"), urgent=True, deadlineMs=200)
        self.assertEqual(Job.Get(e).state, EntryState.RUNNING)
        sleep(.3)
        Job.Refresh()                                   # the scheduler thread does this every tick
        self.assertEqual(Job.Get(e).state, EntryState.KILLED)
        self.assertIn(EntryState.KILLED, Job.FINISHED)

        child: str = Job.Add(Command(self.AB_DEP), dependsOn=e)     # a KILLED parent fails the child
        self.assertEqual(Job.Get(child).state, EntryState.FAILED)
        print("O_DEADLINE")

    def test_AP_urgent_in_prepare(self) -> None:
        """Constructors and prepare hooks run under the Job lock: Run() there must not disturb the queue"""
        seen: list = []

        def hook() -> None:
            seen.append(Job.Run(Command("echo from-hook")).stdout[0])

        e: str = Job.Add(Command(self.AB_DEP), prepare=hook)
        after: str = Job.Add(Command(self.AB_DEP), dependsOn=e)
        self._refreshUntilDone()
        self.assertEqual(seen, ["from-hook"])
        self.assertEqual((Job.Get(e).state, Job.Get(after).state), (EntryState.COMPLETED, EntryState.COMPLETED))
        print("P_URGENT_IN_PREPARE")

    def test_AQ_registry_limit(self) -> None:
        """The registry of system commands keeps only the last URGENT_KEEP finished ones; Flush empties it"""
        keep: int = Job.URGENT_KEEP
        Job.URGENT_KEEP = 5
        try:
            for n in range(8):
                Job.Run(Command("echo " + str(n)))
            self.assertLessEqual(len(Job.urgent), 6)
            self.assertEqual(Job.urgent[-1].command.stdout, ["7"])
        finally:
            Job.URGENT_KEEP = keep
        Job.Flush()
        self.assertEqual(Job.urgent, [])
        print("Q_REGISTRY_LIMIT")


    def test_AS_manyEntries(self) -> None:
        """A folder of 3000 files is queued in seconds (it was cubic: 400 files took 6 s), a tick is short"""
        begin: float = time()
        checksums: list = [Job.Add(Command("true"), runlist="many") for _ in range(3000)]
        barrier: str = Job.Add(Command("true"), runlist="many", waitFor=checksums)
        for c in checksums:
            e: str = Job.Add(Command("true"), runlist="many", dependsOn=c)
            Job.Add(Command("true"), tape="many", runlist="many", dependsOn=e)
        self.assertLess(time() - begin, 5)

        begin = time()
        limit, Job.limit = Job.limit, 0         # nothing is started
        try:
            Job.Refresh()
        finally:
            Job.limit = limit
        self.assertLess(time() - begin, 1)
        self.assertEqual(Job.Get(barrier).state, EntryState.WAITING_FOR_PARENT)
        Job.Flush()
        with self.assertRaises(LookupError):
            Job.Get(barrier)
        print("AS_MANY")

    def test_AT_abortedRunlist(self) -> None:
        """What is added to a runlist that failed already never runs, closing steps excluded; Flush forgets it"""
        f: str = Job.Add(Command("false"), runlist="late")
        self.assertTrue(Job.Wait([f], 10))
        late: str = Job.Add(Command("true"), runlist="late")
        closing: str = Job.Add(Command("true"), runlist="late", always=True)
        self.assertEqual(Job.Get(late).state, EntryState.FAILED)
        self.assertTrue(Job.Wait([closing], 10))
        self.assertEqual(Job.Get(closing).state, EntryState.COMPLETED)
        Job.Flush()
        again: str = Job.Add(Command("true"), runlist="late")
        self.assertTrue(Job.Wait([again], 10))
        self.assertEqual(Job.Get(again).state, EntryState.COMPLETED)
        print("AT_ABORTED")

    def test_AU_killAtExit(self) -> None:
        """Ctrl+C, SIGTERM and a closed terminal end what a command line program started"""
        code: str = ("from backend.Command import Command; from backend.Job import Job; Job.KillAtExit(); "
                     "e = Job.Add(Command('sleep 62.5 | cat'), runlist='x'); Job.Refresh(); print('up', flush=True); Job.Wait([e])")
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            self.assertEqual(p.stdout.readline(), b"up\n")     # type: ignore
            sleep(.2)
            p.send_signal(number)
            self.assertNotEqual(p.wait(10), 0)
            p.stdout.close()                                    # type: ignore
            self.assertEqual(Job.Run(Command("pgrep -x -f 'sleep 62.5'")).stdout, [], number.name)
        print("AU_KILL_AT_EXIT")

    def test_AR_drive(self) -> None:
        """Entry.drive: a tape Entry belongs to its drive, others get it from the request; Registry and Flush can filter"""
        a1: str = Job.Add(Command(self.AB_DEP), drive="wwid-A")
        a2: str = Job.Add(Command("sleep 0.5"), tape="wwid-A", dependsOn=a1)        # drive follows from tape
        b1: str = Job.Add(Command("sleep 0.5"), tape="wwid-B")
        b2: str = Job.Add(Command(self.AB_DEP), drive="wwid-B", dependsOn=b1)
        free: str = Job.Add(Command(self.AB_DEP))                                   # no drive at all
        sys_a: str = Job.Add(Command(self.AB_DEP), urgent=True, drive="wwid-A")     # a SCSI query of drive A
        self.assertEqual([Job.Get(i).drive for i in (a1, a2, b1, b2, free, sys_a)],
                         ["wwid-A", "wwid-A", "wwid-B", "wwid-B", "", "wwid-A"])
        self.assertEqual(Job.Registry(drive="wwid-A").keys(), {a1, a2, sys_a})
        self.assertEqual(Job.Registry(drive="wwid-B").keys(), {b1, b2})
        self.assertEqual(Job.Registry()[a2]["drive"], "wwid-A")
        self.assertEqual(Job.Registry(drive="nobody"), {})

        self.assertTrue(Job.Wait([a1, sys_a], 5))
        Job.Refresh()
        self.assertEqual(Job.Get(a2).state, EntryState.RUNNING)
        self.assertEqual(Job.Get(b1).state, EntryState.RUNNING)

        # the next request of drive A replaces what is left of A, drive B is not touched, not even killed
        Job.Flush(killRunning=False, drive="wwid-A")
        self.assertEqual(Job.Registry().keys(), {a2, b1, b2, free})                 # only the finished ones of A are gone
        Job.Flush(killRunning=True, drive="wwid-A")
        self.assertEqual(Job.Registry().keys(), {b1, b2, free})
        self.assertEqual(Job.Get(b1).state, EntryState.RUNNING)                     # still running
        Job.Flush(killRunning=True)
        self.assertEqual(Job.Registry(), {})
        print("R_DRIVE")


    def test_AZ_journal(self) -> None:
        """Start and end of every queued Entry in the domain JOB, so the concurrency can be read afterwards. System commands are DEBUG."""
        out: io.StringIO = io.StringIO()
        Log.setup("", out, journal=True)
        try:
            Job.Run(Command("true"))                                            # urgent: DEBUG, not shown
            ok: str = Job.Add(Command("sleep 0.2"), action="sleeps")
            bad: str = Job.Add(Command("sh -c 'echo broken >&2; exit 3'"), tape="drive", action="fails")
            unnamed: str = Job.Add(Command("true"))
            slow: str = Job.Add(Command("sleep 5"), action="too slow", deadlineMs=200)
            prep: str = Job.Add(Command("true"), prepare=lambda: 1 / 0, action="needs a file")
            self.assertTrue(Job.Wait([ok, bad, unnamed, slow, prep], 10))
        finally:
            lines: list = out.getvalue().splitlines()
            kept: list = [e for e in Log.entries() if "job" in e]
            Log.setup("", io.StringIO(), journal=True)
        entries: list = [l for l in lines if re.match(r"^<\d>JOB   (START|END)", l)]

        self.assertEqual(len([l for l in entries if " START " in l]), 4)       # the one that fails in prepare never starts
        sleeps: str = [l for l in entries if " END " in l and l.endswith("sleeps")][0]
        self.assertTrue(sleeps.startswith("<6>"), sleeps)
        self.assertIn("COMPLETED", sleeps)
        self.assertRegex(sleeps, r" 0\.[2-9]s ")                                # how long it ran
        self.assertIn("CPU", sleeps)
        failed: str = [l for l in entries if " END " in l and l.endswith("fails")][0]
        self.assertTrue(failed.startswith("<3>") and "FAILED" in failed and "TAPE" in failed, failed)
        at: int = lines.index(failed)                                            # why: under the name, indented
        self.assertEqual(lines[at + 1:at + 3], ["<3>JOB   " + " " * 29 + "exit code 3", "<3>JOB   " + " " * 29 + "STDERR: broken"])
        entry: dict = [e for e in kept if e["action"] == "fails" and e["event"] == "END"][0]
        self.assertEqual((entry["state"], entry["exit_code"], entry["stderr"]), ("FAILED", 3, "broken"))
        self.assertEqual(entry["job"], {"id": bad, "drive": "drive", "kind": "TAPE"})
        self.assertNotIn("details", entry)
        self.assertGreaterEqual(entry["elapsed_ms"], 0)
        killed: str = [l for l in entries if " END " in l and l.endswith("too slow")][0]
        self.assertTrue(killed.startswith("<4>") and "KILLED" in killed, killed)
        self.assertTrue(any(l.endswith("true") for l in entries))                # no name: the command
        never: str = [l for l in entries if l.endswith("needs a file")][0]
        self.assertTrue(lines[lines.index(never) + 1].startswith("<3>JOB   " + " " * 29 + "prepare failed, ZeroDivisionError"), lines)
        self.assertFalse(any("SYS" in l for l in lines))                         # the urgent command is not written
        print("AZ_JOURNAL")

    def test_BA_urgent_is_debug(self) -> None:
        "a system command is written with JOB=DEBUG"
        out: io.StringIO = io.StringIO()
        Log.setup("JOB=DEBUG", out, journal=True)
        try:
            Job.Run(Command("true"))
        finally:
            Log.setup("", io.StringIO(), journal=True)
        self.assertEqual([l[:19] for l in out.getvalue().splitlines() if "SYS" in l], ["<7>JOB   START SYS ", "<7>JOB   END   SYS "])
        print("BA_URGENT_DEBUG")

    def _run(self, *ids: str) -> None:
        self.assertTrue(Job.Wait(list(ids), 10))
        Job.Refresh()

    def test_BA_newListReplacesTheResultsOfACaller(self) -> None:
        """results stay until the caller asks for something new; a running job refuses it; other callers are not touched"""
        Job.Forget()
        first: str = Job.NewList("tape-A")
        a1: str = Job.Add(Command("true"), runlist=first)
        other: str = Job.Add(Command("true"), runlist=Job.NewList("tape-B"))
        loose: str = Job.Add(Command("true"))                                       # no runlist: the host asks on its own
        unknown: str = Job.Add(Command("true"), runlist="made by hand")             # nobody claimed it
        self.assertEqual([Job.Get(i).caller for i in (a1, other, loose, unknown)], ["tape-A", "tape-B", Job.PollCaller(), ""])
        self.assertEqual(Job.Get(a1)._asdict()["caller"], "tape-A")
        self._run(a1, other, loose, unknown)
        self.assertEqual(Job.Get(a1).state, EntryState.COMPLETED)                   # kept

        second: str = Job.NewList("tape-A")
        self.assertNotEqual(second, first)
        self.assertEqual(set(Job.Registry()), {other, loose, unknown})
        self.assertNotIn(first, Job.lists)
        slow: str = Job.Add(Command("sleep 0.5"), runlist=second)
        with self.assertRaises(JobBusy):
            Job.NewList("tape-A")
        self.assertIn(slow, Job.Registry())
        self.assertEqual({c["caller"]: (c["state"], c["entries"]) for c in Job.Summary()},
                         {"tape-A": ("RUNNING", 1), "tape-B": ("COMPLETED", 1), Job.PollCaller(): ("COMPLETED", 1), "": ("COMPLETED", 1)})
        self._run(slow)
        self.assertEqual(Job.NewList("tape-A", "given"), "given")
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            Job.NewList("")
        callers: set = {Job.DriveCaller("naa.1"), Job.DriveCaller("naa.2"), Job.PollCaller(), Job.host}
        self.assertEqual(len(callers), 4)                                           # the look of each drive is a list of its own
        print(".BA_NEW_LIST")

    def test_BB_recycleKeepsWhatIsNeeded(self) -> None:
        """only finished Entries go, and none that another one still waits for; Flush(killRunning=False) the same"""
        done: str = Job.Add(Command("true"))
        slow: str = Job.Add(Command("sleep 0.5"))
        waits: str = Job.Add(Command("true"), waitFor=[done, slow])
        self._run(done)
        for remove in (lambda: Job.Recycle(Job.PollCaller()), lambda: Job.Flush(killRunning=False)):
            remove()
            self.assertEqual(set(Job.Registry()), {done, slow, waits})
        self._run(waits)
        self.assertEqual(Job.Get(waits).state, EntryState.COMPLETED)
        Job.Recycle(Job.PollCaller())
        self.assertEqual(Job.Registry(), {})
        self.assertEqual(Job.state, JobState.EMPTY)
        print(".BB_RECYCLE")

    def test_BC_waitAndRunSurviveRecycling(self) -> None:
        """the heartbeat recycles while others wait: Job.Run() and Job.Wait() still get their result"""
        stop = threading.Event()

        def beat() -> None:
            while not stop.is_set():
                Job.Recycle(Job.PollCaller())
                Job.Refresh()

        thread = threading.Thread(target=beat)
        thread.start()
        try:
            for _ in range(40):
                self.assertEqual(Job.Run(Command("echo hi")).stdout, ["hi"])
            quick: str = Job.Add(Command("true"))
            slow: str = Job.Add(Command("sleep 0.3"))
            try:
                self.assertTrue(Job.Wait([quick, slow], 10))
            except LookupError:
                pass        # gone before Wait() could look: only possible for a finished one
        finally:
            stop.set()
            thread.join()
        print(".BC_WAIT_RECYCLE")

    def test_BD_errorArchive(self) -> None:
        """a failed list goes to the archive once it ended; the same failure counts up; deleted by hand"""
        Job.Forget()

        def write(caller: str, command: str = "sh -c 'echo broken >&2; exit 3'") -> str:
            r: str = Job.NewList(caller)
            bad: str = Job.Add(Command(command), runlist=r, action="WRITE", affects="x")
            follows: str = Job.Add(Command("true"), runlist=r, dependsOn=bad, action="never")
            closing: str = Job.Add(Command("sleep 0.3"), runlist=r, always=True, action="REWIND")
            Job.Wait([bad, follows], 10)
            self.assertEqual(Job.Errors(), self.before)         # the closing step still runs: not yet
            self._run(closing)
            return r

        self.before: list = []
        write("tape-A")
        [error] = Job.Errors()
        self.assertEqual((error["caller"], error["count"]), ("tape-A", 1))
        self.assertEqual(error["errors"], [{"action": "WRITE", "affects": "x", "exit_code": 3, "message": "broken"}])
        self.assertEqual([e["action"] for e in error["entries"]], ["WRITE", "never", "REWIND"])     # the whole list
        Job.Refresh()
        self.assertEqual(Job.Errors()[0]["count"], 1)           # once

        self.before = Job.Errors()
        write("tape-A")                                         # the same again
        [again] = Job.Errors()
        self.assertEqual((again["id"], again["count"], again["first"]), (error["id"], 2, error["first"]))
        self.assertGreater(again["last"], error["last"])
        self.before = Job.Errors()
        write("tape-B")                                         # another caller
        self.before = Job.Errors()
        write("tape-A", "sh -c 'exit 4'")                       # another failure
        self.assertEqual([(e["caller"], e["count"]) for e in Job.Errors()], [("tape-A", 2), ("tape-B", 1), ("tape-A", 1)])

        Job.Add(Command("true"), runlist=Job.NewList("tape-A"))     # new results: the archive stays
        self.assertEqual(len(Job.Errors()), 3)
        self.assertEqual((Job.Forget(error["id"]), Job.Forget(error["id"])), (1, 0))
        self.assertEqual(Job.Forget(), 2)
        self.assertEqual(Job.Errors(), [])
        print(".BD_ARCHIVE")

    def test_BE_errorsOfTheHostAndTheLimit(self) -> None:
        """a failed system command is an error of the poll caller, removed from the registry or not; the archive is limited"""
        Job.Forget()
        for _ in range(3):
            Job.Run(Command("false"))
        Job.Recycle(Job.PollCaller())
        self.assertEqual(Job.Registry(), {})
        [error] = Job.Errors()
        self.assertEqual((error["caller"], error["count"]), (Job.PollCaller(), 3))
        with mock.patch.object(ErrorArchive, "KEEP", 2):
            for code in (5, 6, 7):
                Job.Run(Command(f"sh -c 'exit {code}'"))
                Job.Errors()
            self.assertEqual([e["errors"][0]["exit_code"] for e in Job.Errors()], [6, 7])
        Job.Forget()
        print(".BE_HOST_ERRORS")

    def test_BF_then(self) -> None:
        """`then` runs once after a step that completed, never otherwise, and cannot fail the step"""
        out: io.StringIO = io.StringIO()
        Log.setup("", out, journal=True)
        self.addCleanup(Log.setup, "", io.StringIO())
        done: list = []
        good: str = Job.Add(Command("true"), then=lambda: done.append("good"))
        bad: str = Job.Add(Command("false"), then=lambda: done.append("bad"))
        broken: str = Job.Add(Command("true"), then=lambda: 1 / 0, action="followed")
        child: str = Job.Add(Command("true"), dependsOn=broken)
        self.assertTrue(Job.Wait([good, bad, child], 10))
        Job.Refresh()
        self.assertEqual(done, ["good"])
        self.assertEqual((Job.Get(broken).state, Job.Get(child).state), (EntryState.COMPLETED, EntryState.COMPLETED))
        self.assertRegex(out.getvalue(), r"<3>JOB   THEN  CPU  COMPLETED +followed\n<3>JOB +what follows failed, ZeroDivisionError")
        with self.assertRaises(ValueError):
            Job.Add(Command("true"), urgent=True, then=lambda: None)
        print(".BF_THEN")

    def test_BG_flushCountsWhatRuns(self) -> None:
        """a Flush says that it killed something only if something still ran"""
        out: io.StringIO = io.StringIO()
        Log.setup("", out, journal=True)
        self.addCleanup(Log.setup, "", io.StringIO())
        Job.Add(Command("true"), action="ended, nobody looked")
        Job.Refresh()
        sleep(0.3)
        Job.Flush()
        self.assertNotIn("killed", out.getvalue())
        Job.Add(Command("sleep 5"))
        Job.Refresh()
        Job.Flush()
        self.assertIn("1 running entries killed", out.getvalue())
        print(".BG_FLUSH_COUNTS")

    def test_BH_flushed(self) -> None:
        """who keeps an Entry sees whether it was flushed unfinished, or only forgotten after its end"""
        ended: Entry = Job.Get(Job.Add(Command("true")))
        waiting: Entry = Job.Get(Job.Add(Command("sleep 5")))
        self.assertTrue(Job.Wait([ended.id], 10))
        self.assertFalse(Job.Flushed(ended))
        self.assertFalse(Job.Flushed(waiting))          # still in the registry

        Job.Flush(killRunning=False)                    # forgets the finished ones only
        self.assertFalse(Job.Flushed(ended))            # gone, but it ended: its result counts
        self.assertFalse(Job.Flushed(waiting))

        Job.Flush()
        self.assertTrue(Job.Flushed(waiting))           # gone unfinished: it never ends
        self.assertNotIn(waiting.state, Job.FINISHED)
        print(".BH_FLUSHED")

    def test_BI_cancel(self) -> None:
        """
        a cancel ends what runs and what waits of the entries given only; the kept closing steps run, a call is waited
        for, a flushed one ends. What it ended is a WARNING, no ERROR, and the list gets no ABORT: CANCEL said it.
        """
        out: io.StringIO = io.StringIO()
        Log.setup("", out, journal=True)
        self.addCleanup(Log.setup, "", io.StringIO(), journal=True)
        for keepClosing in (True, False):       # cancel keeps the closing step, abort keeps nothing
            Job.Flush()
            running: Entry = Job.Get(Job.Add(Command("sleep 30 | cat"), tape="d", runlist="c"))
            waiting: Entry = Job.Get(Job.Add(Command("true"), tape="d", runlist="c", dependsOn=running.id))
            closing: Entry = Job.Get(Job.Add(Command("true"), tape="d", runlist="c", always=True, waitFor=[running.id]))
            call: Entry = Job.Get(Job.Add(CallCommand(sleep, 0.3), tape="e", runlist="c"))     # a rewind cannot be interrupted
            other: Entry = Job.Get(Job.Add(Command("sleep 0.3"), tape="f", runlist="other"))
            Job.Refresh()
            self.assertEqual((running.state, call.state, other.state), (EntryState.RUNNING,) * 3)

            begin: float = time()
            Job.Cancel([running, waiting, closing, call], keep=[closing.id] if keepClosing else [])
            self.assertLess(time() - begin, 1)
            self.assertEqual(waiting.state, EntryState.FAILED)
            self.assertEqual(closing.state is EntryState.FAILED, not keepClosing)
            self.assertTrue(Job.Wait([running.id, waiting.id, closing.id, call.id, other.id], 10))
            self.assertEqual((running.state, running.error), (EntryState.FAILED, "cancelled on request"))
            self.assertEqual(waiting.error, "cancelled on request")
            self.assertEqual(closing.state, EntryState.COMPLETED if keepClosing else EntryState.FAILED)
            self.assertEqual((call.state, call.error), (EntryState.COMPLETED, ""))
            self.assertEqual((other.state, other.error), (EntryState.COMPLETED, ""))
            self.assertEqual([e.ended for e in (running, waiting, closing, call)], [True, True, not keepClosing, False])
        self.assertEqual(Job.Run(Command("pgrep -x -f 'sleep 30'")).stdout, [])
        ends: list = [l for l in out.getvalue().splitlines() if re.match(r"^<\d>JOB   END .* FAILED", l)]
        self.assertEqual([l[:3] for l in ends], ["<4>"] * 2, ends)          # the killed one, once per round
        self.assertIn("CANCEL", out.getvalue())
        self.assertNotIn("ABORT", out.getvalue())

        flushed: Entry = Job.Get(Job.Add(Command("sleep 30"), runlist="f"))
        Job.Refresh()
        Job.Flush()                             # gone unfinished: without a cancel it would never end
        Job.Cancel([flushed], keep=[flushed.id])       # a closing step that cannot run any more
        self.assertEqual((flushed.state, flushed.error), (EntryState.FAILED, "cancelled on request"))
        print(".BI_CANCEL")

    def test_BJ_stop(self) -> None:
        """
        a prepare hook that raises JobStop ends its job on purpose: the entry fails with the reason, what depends on it
        does not run, the closing step does; a WARNING with the reason, no ERROR and no ABORT
        """
        out: io.StringIO = io.StringIO()
        Log.setup("", out, journal=True)
        self.addCleanup(Log.setup, "", io.StringIO(), journal=True)

        def stop() -> None:
            raise JobStop("another tape")

        check: Entry = Job.Get(Job.Add(Command("true"), tape="d", runlist="s", prepare=stop, action="CHECK"))
        after: Entry = Job.Get(Job.Add(Command("true"), tape="d", runlist="s", dependsOn=check.id))
        closing: Entry = Job.Get(Job.Add(Command("true"), tape="d", runlist="s", always=True, waitFor=[after.id]))
        self.assertTrue(Job.Wait([check.id, after.id, closing.id], 10))
        self.assertEqual((check.state, check.error, check.ended), (EntryState.FAILED, "another tape", True))
        self.assertEqual((after.state, after.command.didRun), (EntryState.FAILED, False))
        self.assertEqual(closing.state, EntryState.COMPLETED)
        ends: list = [l for l in out.getvalue().splitlines() if re.match(r"^<\d>JOB   END .* FAILED", l)]
        self.assertEqual([l[:3] for l in ends], ["<4>"], ends)          # the check only: what never ran says nothing
        self.assertIn("another tape", out.getvalue())
        self.assertNotIn("<3>", out.getvalue())
        self.assertNotIn("ABORT", out.getvalue())
        print(".BJ_STOP")

if __name__ == '__main__':
    print("UT_Job:")
    unittest.main()