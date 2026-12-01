import re
import threading
import time
from typing import Any, Callable, Tuple

from backend.Command import Command

class CallCommand(Command):

    """
    #### === CALLCOMMAND ======================================================

    A `Command` that is a function and not a process: `CallCommand(TD_Ioctl.rewind, "/dev/nst0")`. For `Job` it is the same
    thing (`Job.Add()`, `Job.Run()`): the function runs in a thread, `status()` looks whether it is done.

    | Var                | Description                                                                         |
    |--------------------|-------------------------------------------------------------------------------------|
    | `self.cmd`         | The call as text, e.g. `TD_Ioctl.rewind('/dev/nst0')`                               |
    | `self.result`      | What the function returned                                                          |
    | `self.exitCode`    | 0 if the function returned, else `exitCode` of the exception it raised, else 1      |
    | `self.stderr`      | The message of the exception                                                        |

    A function cannot be interrupted. `kill()` only says so: the Command keeps `running` until the function returns,
    exactly like a process that does not die. `Job` gives it up (state `KILLED`), the thread ends when the function does.
    It is a `Command`, so it has the progress of one: `expected_ms` makes it a time, there are no bytes to count.
    """

    def __init__(self, function: Callable[..., Any], *args: Any) -> None:
        super().__init__(function.__qualname__ + "(" + ", ".join(repr(a) for a in args) + ")")
        self.function: Callable[..., Any] = function
        self.args: tuple = args

    def describe(self) -> Tuple[str, str]:
        "`readAttributes('/dev/nst0')` -> `(\"READ_ATTRIBUTES\", \"/dev/nst0\")`"
        name: str = getattr(self.function, "__name__", "call")
        first: Any = self.args[0] if self.args else ""
        return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).upper(), first if isinstance(first, str) else ""

    def start(self) -> None:
        self._thread = threading.Thread(target=self._call, daemon=True)
        self.closed = False
        self.running = True
        self.didRun = True
        self.startedAt = time.monotonic()
        self._thread.start()

    def _call(self) -> None:
        try:
            self.result = self.function(*self.args)
            code: int = 0
        except Exception as ex:
            self.stderr.append(str(ex))
            code = getattr(ex, "exitCode", 1)
        self._code = code           # last: status() takes the result over when this is set

    def status(self) -> None:
        if self._thread is None or (self.closed and not self.running):
            return
        if self._code is None:
            self.running = True
            return
        self.running = False
        self.endedMs = int((time.monotonic() - self.startedAt) * 1000)
        self.exitCode = self._code
        self.closed = True

    def kill(self) -> None:
        self.status()
        if self.running:
            self.signalled = True
            self.status_msg.append("[INFO] A call cannot be interrupted, it runs until the function returns")

    def cleanup(self) -> None:
        self.status()

    def _clear(self) -> None:
        super()._clear()
        self._thread: threading.Thread | None = None
        self._code: int | None = None
        self.result: Any = None
