import os
import signal
import subprocess
import json
import threading
import time
from typing import List, Tuple

class Command:

    """
    One shell command. Its owner builds it, only `Job` starts it; `status()` takes the result over. Secrets go through
    `env` or `stdin`, never the command line. See docs/backend/Command.md.
    """

    KILL_GRACE: float = 0.1     # seconds to wait after SIGTERM, and again after SIGKILL

    def __init__(self, cmd: str, filesize: int = -1, raw: bool = False, env: dict = None, stdin: bytes = None,    # type: ignore
                 secret: bool = False) -> None:
        self.cmd: str = cmd
        self.stdin: bytes | None = stdin        # released by start()
        self.stdinSize: int = -1 if stdin is None else len(stdin)
        self.filesize: int = filesize
        self.raw: bool = raw
        self.secret: bool = secret
        self.env: dict = env or {}
        self.expected_ms: int = 0
        self._clear()

    @staticmethod
    def quote(text: str) -> str:
        # 'it's' -> 'it'\''s', so any path survives the shell
        return "'" + text.replace("'", "'\\''") + "'"

# --- PUBLIC FUNCTIONS ----------------------------------------------------------------------------

    def start(self):
        if self.cmd == "":
            raise ValueError("ERROR: Process cannot be initiated, command string empty")

        data: bytes | None = self.stdin
        self.stdin = None       # secrets are not kept longer than needed

        self.process = subprocess.Popen(
            args="exec " + self.cmd,
            shell=True,
            stdin=subprocess.DEVNULL if data is None else subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,     # its own process group, kill() reaches every program of a pipe
            text=False,
            env={**os.environ, **self.env}
        )
        self.closed = False
        self.pid = self.process.pid
        self.running = True
        self.didRun = True
        self.startedAt = time.monotonic()
        self.io_path = f"/proc/{self.pid}/io"

        self.readers = [threading.Thread(target=self._read_stdout, daemon=True),
                        threading.Thread(target=self._read_stderr, daemon=True)]
        if data is not None:
            self.readers.append(threading.Thread(target=self._write_stdin, args=(data,), daemon=True))
        for reader in self.readers:
            reader.start()
        self.status()
        if not self.quiet:
            print("[EXEC] " + json.dumps(self._asdict(), indent=2))

    def errorLines(self) -> List[str]:
        "STDERR as lines of text, also of a raw Command, which keeps it as hex"
        if not self.raw:
            return self.stderr
        lines: List[str] = []
        for part in self.stderr:
            try:
                lines.extend(bytes.fromhex(part).decode("utf-8", errors="replace").splitlines())
            except ValueError:      # text still: the Command turned raw because of its STDOUT
                lines.append(part)
        return lines

    def describe(self) -> Tuple[str, str]:
        "`(action, affects)` of a `Job` Entry that was not given any"
        return "RUN", self.cmd[:100]

    def feed(self, data: bytes) -> None:
        """The standard input, for a command made with `stdin=b""` that gets its content later (a TOC that is sealed right before it is written)."""
        if self.didRun:
            raise RuntimeError("The command was started already")
        self.stdin = data
        self.stdinSize = len(data)

    def kill(self) -> None:
        """
        SIGTERM to the process group (every program of a pipe), then SIGKILL. Waits 2 * KILL_GRACE at most, plus `cleanup()`.
        A process in uninterruptible sleep is given up, `running` stays True until it is gone.
        """
        self.status()
        if self.running:    # never signal a finished PID, the kernel may have reused it
            self.signalled = True
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(self.pid, sig)
                except ProcessLookupError:
                    break
                except OSError as e:
                    self.status_msg.append(f"[ERROR] killing process: {str(e)}")
                    break
                end: float = time.monotonic() + self.KILL_GRACE
                while self._alive() and time.monotonic() < end:
                    time.sleep(0.005)
                if not self._alive():
                    break
        self.status()

    def _alive(self) -> bool:
        """The process runs. After a kill also: any other program of its group, the shell of a pipe may end first."""
        if self.process.poll() is None:
            return True
        if not self.signalled:
            return False
        try:
            os.killpg(self.pid, 0)
            return True
        except ProcessLookupError:
            return False
        except OSError:
            return True

    def cleanup(self) -> None:
        if self.process and not self.closed:
            for reader in self.readers:     # read STDOUT/STDERR completely before closing
                reader.join(timeout=1)
            if not any(reader.is_alive() for reader in self.readers):   # closing what a thread still reads would block for good
                self.process.stdout.close() # type: ignore
                self.process.stderr.close() # type: ignore
            self.process.wait()
            self.closed = True

    def reset(self) -> None:
        self.cleanup()
        self._clear()

    def status(self) -> None:
        if self.process is None or (self.closed and not self.running):
            return      # not started, or its result is taken already

        if self._alive():
            self.running = True

            if not self.permError: 
                self._pollIOfile()
        else:
            self.running = False
            self.endedMs = int((time.monotonic() - self.startedAt) * 1000)
            self.exitCode = self.process.returncode
            self.cleanup()

    def elapsed_ms(self) -> int:
        if not self.startedAt:
            return 0
        return int((time.monotonic() - self.startedAt) * 1000) if self.running else self.endedMs

    def progress(self) -> float:
        "How far the command is, 0 to 1, `-1` if nothing tells (no `filesize`, no `expected_ms`, or the I/O file cannot be read)."
        self.status()
        if self.didRun and not self.running:
            return 1.0 if self.exitCode == 0 else -1.0
        if not self.didRun:
            return 0.0
        if self.filesize > 0 and self.rchar >= 0:
            return min(self.rchar / self.filesize, 0.99)
        if self.expected_ms > 0:
            return min(self.elapsed_ms() / self.expected_ms, 0.99)
        return -1.0

    def _asdict(self) -> dict:
        self.status()
        data = {
            "cmd": self.cmd,
            "pid": self.pid,
            "running": self.running,
            "quiet": self.quiet,

            "process": str(type(self.process)),
            "closed": self.closed,
            "did_ran": self.didRun,
            "killed": self.killed,
            "status_msg": self.status_msg,

            "filesize": self.filesize,
            "progress": round(self.progress(), 3),
            "elapsed_ms": self.elapsed_ms(),
            "stdin_bytes": self.stdinSize,
            "permission_error": self.permError,
            "io_path": self.io_path,
            "io": self.io,

            "raw": self.raw,
            "exit_code": self.exitCode,
            "stdout": [] if self.secret else self.stdout,
            "stderr": self.stderr,
        }
        return data

    def __str__(self):
        return json.dumps(self._asdict(), indent=2)

# --- PRIVATE FUNCTIONS ---------------------------------------------------------------------------

    def _clear(self) -> None:
        self.pid: int = -1
        self.startedAt: float = 0.0
        self.endedMs: int = 0
        self.running: bool = False
        self.quiet: bool = True
        self.process: subprocess.Popen = None # type: ignore
        self.readers: List[threading.Thread] = []

        self.closed: bool = True
        self.didRun: bool = False
        self.killed: bool = False
        self.signalled: bool = False
        self.status_msg: List[str] = []

        self.permError: bool = False
        self.io: List[str] = []
        self.io_path: str = ""
        self.rchar: int = -1        # bytes read so far, the most of the process and of the programs of its pipe, -1 unknown

        self.exitCode: int = -1
        self.stdout: List[str] = []
        self.stderr: List[str] = []

    def _pollIOfile(self) -> None:
        if not self.permError:
            try:
                with open(self.io_path, "r") as f:
                    self.io = [line.rstrip('\n') for line in f.readlines()]
                self.rchar = max([self._rchar(self.io)] + [self._childRchar(child) for child in self._children()])
            except PermissionError:
                self.status_msg.append("[INFO] Insufficient Permissions: Can't read file " + self.io_path)
                self.permError = True
            except (FileNotFoundError, ProcessLookupError):
                pass    # ended meanwhile, or killed while another program of its pipe is still there

    @staticmethod
    def _rchar(io: List[str]) -> int:
        for line in io:
            if line.startswith("rchar:"):
                return int(line.split(":")[1])
        return -1

    def _children(self) -> List[int]:
        "The programs of a pipe are children of the shell that was started. A single program has none."
        try:
            with open("/proc/" + str(self.pid) + "/task/" + str(self.pid) + "/children") as f:
                return [int(pid) for pid in f.read().split()]
        except (OSError, ValueError):
            return []

    def _childRchar(self, pid: int) -> int:
        try:
            with open("/proc/" + str(pid) + "/io") as f:
                return self._rchar([line.rstrip('\n') for line in f.readlines()])
        except OSError:
            return -1       # ended meanwhile, or not ours to read

    def _write_stdin(self, data: bytes) -> None:
        try:
            self.process.stdin.write(data)  # type: ignore
        except OSError:
            pass    # the process ended (or was killed) before it read everything: its exit code tells
        finally:
            try:
                self.process.stdin.close()  # type: ignore
            except OSError:
                pass

    def _read_stdout(self):
        self._read(self.process.stdout, stderr=False)   # type: ignore

    def _read_stderr(self):
        self._read(self.process.stderr, stderr=True)    # type: ignore

    def _read(self, stream, stderr: bool) -> None:
        out: List[str] = self.stderr if stderr else self.stdout
        name: str = "STDERR" if stderr else "STDOUT"
        parts: List[str] = []   # raw output is joined once at the end: `+=` on a big string is quadratic

        for element in stream:
            if self.raw:
                parts.append(element.hex())
                continue
            try:
                out.append(element.decode('utf-8').rstrip('\n'))
            except UnicodeDecodeError:
                self.status_msg.append("[ERROR] String cannot be parsed, " + name + " converted to hex")
                self.raw = True
                self._convertToRaw(element, stderr=stderr)

        if parts:
            out[:] = [(out[0] if out else "") + "".join(parts)]

    def _convertToRaw(self, element: bytes, stderr: bool = False) -> None:
        _tmp: List[str] = []
        _current: str = ""

        if not stderr:
            _tmp = self.stdout
        else:
            _tmp = self.stderr

        for line in _tmp:
            _current += ''.join(format(char, '02x') for char in line.encode('utf-8'))
            _current += "0a"   # this adds the line terminator, which was prior the list seperator
        _current += ''.join(format(byte, '02x') for byte in element)

        _tmp.clear()    # delete all encoded data
        _tmp.append(_current)   # append all data

        if not stderr:
            self.stdout = _tmp
        else:
            self.stderr = _tmp