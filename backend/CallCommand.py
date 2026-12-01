import re
import threading
import time
from typing import Any, Callable, Tuple

from backend.Command import Command

class CallCommand(Command):

    """
    A function run as a `Command`, in a thread: `CallCommand(TD_Ioctl.rewind, "/dev/nst0")`. It cannot be interrupted;
    `Job` gives it up at its deadline. See docs/backend/CallCommand.md.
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
