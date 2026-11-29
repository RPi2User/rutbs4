"""
Everything that is asked of a tape drive except `dd`: ioctls on the non-rewinding device (`/dev/nstX`) of the kernel driver (`st`).
No `mt`, no sg3_utils, no `/dev/sgX`.

`TD_Ioctl` is a static class, a library: `TD_Ioctl.rewind("/dev/nst0")`. For `Job` it is a step like `dd`, wrapped in a
`CallCommand` (`CallCommand(TD_Ioctl.rewind, "/dev/nst0")`): the drive works on one thing at a time. `status()` and `serial()` are
asked at once, they do not move the tape and never wait for long, see `TapeDrive`.

| `TD_Ioctl.`                       | Description                                                          |
|-----------------------------------|----------------------------------------------------------------------|
| `rewind(device)`                  | Rewind and variable block mode, returns when the tape is at its begin |
| `eject(device)`                   | Rewind and unload                                                    |
| `load(device)`                    | Loads a cartridge that sits in the drive but is unloaded             |
| `status(device)`                  | MTIOCGET: tape, write protect, begin of tape, density                |
| `ready(device)`                   | TEST UNIT READY, and the sense of a drive that is not                |
| `explain(answer)`                 | An answer of `ready()` as exit code: 10, 12, 13, or 0 if unknown     |
| `serial(device)`                  | INQUIRY, VPD page 0x80                                               |
| `readAttributes(device)`          | The cartridge memory, the raw answer                                 |
| `writeAttributes(device, values)` | The cartridge memory: name, version, label                           |
| `key()`                           | Our reservation key: the first 8 bytes of `/etc/machine-id` (`tbkd` if there is none) |
| `reserve(device)`                 | Registers `key()` and reserves the drive exclusively (PERSISTENT RESERVE OUT) |
| `release(device)`                 | Releases the reservation and removes the registration, only with our key |
| `reservation(device)`             | PERSISTENT RESERVE IN: `{"keys": [...], "holder": "", "mine": bool}` |

Every function raises `TD_Error` (an `OSError`) if the driver refuses. Its `exitCode` is what a step says to `TapeDrive`:

| `exitCode`      | Meaning                                                       |
|-----------------|---------------------------------------------------------------|
| `NO_MEDIUM` 10  | no tape in the drive (ENOMEDIUM)                              |
| `BUSY` 11       | somebody else has the device open, e.g. a running dd (EBUSY)  |
| `NOT_READY` 12  | the drive loads or unloads a tape right now                   |
| `UNLOADED` 13   | a cartridge is in the drive, but unloaded (after an eject, until it is taken out) |
| `RESERVED` 14   | somebody else holds the reservation of the drive (SCSI status 0x18)  |
| 1               | everything else                                               |

What a drive says is a help, never the truth: `TapeDrive` keeps the state in software. Where a drive says nothing useful
(`ready()` fails, or answers something unknown) a rewind that is refused with EIO is `NOT_READY`, as it was before.
Measured on an LTO-3 (IBM ULTRIUM-TD3) and an LTO-8 (IBM ULT3580-HH8), TEST UNIT READY after an eject: `04/02` while the cartridge is
still in the drive (`MTIOCGET`: not online, not "no tape"), `3A/00` when it is taken out (`noTape`), `04/01` while it loads after it is put in
again (9 s on the LTO-3, 15 s on the LTO-8), then ready. `load()` brings a cartridge back that is still in the drive (14 s on both), nobody
has to take it out. After a load the driver does not say begin of tape (`beginOfTape: False`), only a rewind does.

The device is opened with O_NONBLOCK: a normal open waits 2 minutes for a tape if there is none (`dd` does, too).
So a rewind answers at once and is the way to ask the drive whether it can take an order.

TODO: mt-st does block until ejecting / rewinding is complete. Why does mt-st "know" that rewind/eject is complete?

A rewind also switches the drive to variable block mode (MTSETBLK 0): then every write of `dd` is one block on the tape
and the last block of a file may be shorter. In a fixed mode (`mt setblk 512`, `/etc/stinit.def`, another program) the
block size of `dd` has no effect on the tape, and a file that is no multiple of the block fails. A rewind alone does not
change the mode. If the drive refuses the switch the rewind fails, before anything is written.
"""

import ctypes
import errno
import fcntl
import os
import struct
from typing import List


class SG_Header(ctypes.Structure):
    """struct sg_io_hdr"""
    _fields_ = [("interface_id", ctypes.c_int), ("dxfer_direction", ctypes.c_int), ("cmd_len", ctypes.c_ubyte),
                ("mx_sb_len", ctypes.c_ubyte), ("iovec_count", ctypes.c_ushort), ("dxfer_len", ctypes.c_uint),
                ("dxferp", ctypes.c_void_p), ("cmdp", ctypes.c_void_p), ("sbp", ctypes.c_void_p),
                ("timeout", ctypes.c_uint), ("flags", ctypes.c_uint), ("pack_id", ctypes.c_int),
                ("usr_ptr", ctypes.c_void_p), ("status", ctypes.c_ubyte), ("masked_status", ctypes.c_ubyte),
                ("msg_status", ctypes.c_ubyte), ("sb_len_wr", ctypes.c_ubyte), ("host_status", ctypes.c_ushort),
                ("driver_status", ctypes.c_ushort), ("resid", ctypes.c_int), ("duration", ctypes.c_uint),
                ("info", ctypes.c_uint)]


class SCSI_Refused(OSError):
    "A SCSI command that the drive, the HBA or the kernel refused; `sense` is what the drive said, if anything."

    def __init__(self, message: str, sense: bytes = b"", status: int = 0) -> None:
        super().__init__(errno.EIO, message)
        self.sense: bytes = sense
        self.status: int = status       # SCSI status, 0x18 is a reservation conflict


class TD_Error(OSError):
    "The driver refused. `exitCode` is the answer of a step, see `TD_Ioctl`."

    def __init__(self, exitCode: int, message: str) -> None:
        super().__init__(message)
        self.exitCode: int = exitCode


class TD_Ioctl:

    # mtio: the kernel headers, linux/mtio.h
    MTIOCTOP: int = 0x40086D01      # _IOW('m', 1, struct mtop {short mt_op; int mt_count;})
    MTIOCGET: int = 0x80306D02      # _IOR('m', 2, struct mtget)
    MTREW: int = 6
    MTOFFL: int = 7                 # rewind and unload
    MTLOAD: int = 30
    MTSETBLK: int = 20
    OPERATIONS: dict = {"rewind": [(MTREW, 1), (MTSETBLK, 0)], "eject": [(MTOFFL, 1)], "load": [(MTLOAD, 1)]}      # (operation, count)
    GMT_BOT: int = 0x40000000
    GMT_WR_PROT: int = 0x04000000
    GMT_ONLINE: int = 0x01000000
    GMT_DR_OPEN: int = 0x00040000   # no tape
    NO_MEDIUM: int = 10
    BUSY: int = 11
    NOT_READY: int = 12
    UNLOADED: int = 13
    RESERVED: int = 14

    # SG_IO, linux/sg.h
    SG_Header = SG_Header
    SG_IO: int = 0x2285
    DXFER_NONE, DXFER_TO_DEV, DXFER_FROM_DEV = -1, -2, -3
    TIMEOUT_MS: int = 20000

    # READ / WRITE ATTRIBUTE (SPC), the cartridge memory
    READ_ATTRIBUTE: int = 0x8C
    WRITE_ATTRIBUTE: int = 0x8D
    ATTRIBUTE_BUFFER: int = 8192
    ATTRIBUTES: list = [(0x0801, 1, 32), (0x0802, 1, 8), (0x0803, 2, 160)]      # id, format (1 ASCII, 2 text), length

    # PERSISTENT RESERVE IN / OUT (SPC). Exclusive access: nobody on another path or host can use the drive, only the holder. The
    # reservation belongs to the path (initiator port), not to the program: a process of this host on the same path is not stopped.
    PR_IN: int = 0x5E
    PR_OUT: int = 0x5F
    PR_READ_KEYS, PR_READ_RESERVATION = 0, 1
    PR_RESERVE, PR_RELEASE, PR_REGISTER_IGNORE = 1, 2, 6      # register and ignore an existing key: also after a restart
    PR_EXCLUSIVE: int = 3
    RESERVATION_CONFLICT: int = 0x18
    MACHINE_ID: str = "/etc/machine-id"

# --- THE STEPS -----------------------------------------------------------------------------------

    @staticmethod
    def rewind(device: str) -> None:
        TD_Ioctl._guarded("rewind", device, lambda: TD_Ioctl._operate("rewind", device))

    @staticmethod
    def eject(device: str) -> None:
        TD_Ioctl._guarded("eject", device, lambda: TD_Ioctl._operate("eject", device))

    @staticmethod
    def load(device: str) -> None:
        TD_Ioctl._guarded("load", device, lambda: TD_Ioctl._operate("load", device))

# --- THE QUESTIONS -------------------------------------------------------------------------------

    @staticmethod
    def status(device: str) -> dict:
        """
        What the driver knows about the tape, MTIOCGET: `noTape`, `writeProtect`, `beginOfTape`, `density` (the
        SCSI density code of the medium, e.g. 0x44), `blocksize` (0 = variable). EBUSY if the drive works.
        """
        return TD_Ioctl._guarded("status", device, lambda: TD_Ioctl._status(device))

    @staticmethod
    def ready(device: str) -> dict:
        """
        TEST UNIT READY: `{"ready": True}`, or why the drive is not: `{"ready": False, "sense_key": 2, "asc": 0x3A, "ascq": 0}`.
        TD_Error if the drive does not answer with a sense (a drive may say nothing, do not rely on it).
        """
        def ask() -> dict:
            try:
                TD_Ioctl._scsi(device, bytes(6), 0, timeoutMs=2000)
            except SCSI_Refused as e:
                if len(e.sense) < 14:
                    raise
                return {"ready": False, "sense_key": e.sense[2] & 0x0F, "asc": e.sense[12], "ascq": e.sense[13]}
            return {"ready": True}
        return TD_Ioctl._guarded("ready", device, ask)

    @staticmethod
    def explain(answer: dict) -> int:
        """What an answer of `ready()` means as exit code of a step: `NO_MEDIUM`, `UNLOADED` or `NOT_READY`, 0 if it says nothing we know."""
        if answer.get("sense_key") == 2:
            if answer["asc"] == 0x3A:
                return TD_Ioctl.NO_MEDIUM
            if (answer["asc"], answer["ascq"]) == (0x04, 0x02):
                return TD_Ioctl.UNLOADED
            if answer["asc"] == 0x04:
                return TD_Ioctl.NOT_READY
        return 0

    @staticmethod
    def serial(device: str) -> str:
        """INQUIRY, VPD page 0x80 (unit serial number)."""
        def ask() -> str:
            answer: bytes = TD_Ioctl._scsi(device, bytes([0x12, 1, 0x80, 0, 252, 0]), 252, timeoutMs=2000)
            return answer[4:4 + answer[3]].decode("ascii", errors="replace").strip() if len(answer) > 4 else ""
        return TD_Ioctl._guarded("serial", device, ask)

    @staticmethod
    def readAttributes(device: str) -> bytes:
        return TD_Ioctl._guarded("readattr", device, lambda: TD_Ioctl._scsi(
            device, struct.pack(">BB8xIBB", TD_Ioctl.READ_ATTRIBUTE, 0, TD_Ioctl.ATTRIBUTE_BUFFER, 0, 0), TD_Ioctl.ATTRIBUTE_BUFFER))

    @staticmethod
    def writeAttributes(device: str, values: List[str]) -> None:
        def write() -> None:
            data: bytes = TD_Ioctl.attributeData(values)
            TD_Ioctl._scsi(device, struct.pack(">BB8xIBB", TD_Ioctl.WRITE_ATTRIBUTE, 0, len(data), 0, 0), data=data)   # byte for byte what sg_write_attr sends
        TD_Ioctl._guarded("writeattr", device, write)

    @staticmethod
    def attributeData(values: List[str]) -> bytes:
        """The parameter list of WRITE ATTRIBUTE: application name, application version, user medium text label."""
        body: bytes = b""
        for (attrId, fmt, length), value in zip(TD_Ioctl.ATTRIBUTES, values):
            raw: bytes = value.encode("utf-8" if fmt == 2 else "ascii")
            if len(raw) > length:
                raise ValueError("Attribute 0x%04x is longer than %d bytes" % (attrId, length))
            body += struct.pack(">HBH", attrId, fmt, length) + raw.ljust(length, b"\0" if fmt == 2 else b" ")
        return struct.pack(">I", len(body)) + body

    @staticmethod
    def key() -> bytes:
        "The key that registers us: the first 8 bytes of the machine id, so every host has its own. `tbkd` where there is none."
        try:
            with open(TD_Ioctl.MACHINE_ID) as f:
                return bytes.fromhex(f.read().strip()[:16].ljust(16, "0"))
        except (OSError, ValueError):
            return b"tbkd".ljust(8, b"\0")

    @staticmethod
    def reserve(device: str) -> None:
        """The drive is ours alone. Register the key (also if it is registered already), then reserve; TD_Error `RESERVED` if somebody else holds it."""
        def work() -> None:
            TD_Ioctl._reserveOut(device, TD_Ioctl.PR_REGISTER_IGNORE, 0, b"\0" * 8, TD_Ioctl.key())
            TD_Ioctl._reserveOut(device, TD_Ioctl.PR_RESERVE, TD_Ioctl.PR_EXCLUSIVE, TD_Ioctl.key(), b"\0" * 8)
        TD_Ioctl._guarded("reserve", device, work)

    @staticmethod
    def release(device: str) -> None:
        "Gives the drive back: release, then remove the registration. A reservation of somebody else is not touched (`RESERVED`)."
        def work() -> None:
            TD_Ioctl._reserveOut(device, TD_Ioctl.PR_RELEASE, TD_Ioctl.PR_EXCLUSIVE, TD_Ioctl.key(), b"\0" * 8)
            TD_Ioctl._reserveOut(device, TD_Ioctl.PR_REGISTER_IGNORE, 0, b"\0" * 8, b"\0" * 8)       # registers key 0: removes ours
        TD_Ioctl._guarded("release", device, work)

    @staticmethod
    def reservation(device: str) -> dict:
        "Who is registered and who holds the drive (hex keys). `mine` is True if it is us."
        def ask() -> dict:
            def read(action: int) -> bytes:
                return TD_Ioctl._scsi(device, struct.pack(">BBxxxxxHx", TD_Ioctl.PR_IN, action, 512), 512, timeoutMs=2000)
            keys: bytes = read(TD_Ioctl.PR_READ_KEYS)
            held: bytes = read(TD_Ioctl.PR_READ_RESERVATION)
            count: int = min(int.from_bytes(keys[4:8], "big"), len(keys) - 8) // 8
            holder: str = held[8:16].hex() if int.from_bytes(held[4:8], "big") >= 16 else ""
            return {"keys": [keys[8 + 8 * n:16 + 8 * n].hex() for n in range(count)], "holder": holder,
                    "mine": holder != "" and holder == TD_Ioctl.key().hex()}
        return TD_Ioctl._guarded("reservation", device, ask)

    @staticmethod
    def exitCode(number: int) -> int:
        return {errno.ENOMEDIUM: TD_Ioctl.NO_MEDIUM, errno.EBUSY: TD_Ioctl.BUSY}.get(number, 1)

# --- PRIVATE FUNCTIONS ---------------------------------------------------------------------------

    @staticmethod
    def _reserveOut(device: str, action: int, kind: int, key: bytes, newKey: bytes) -> None:
        "PERSISTENT RESERVE OUT: the parameter list is 24 bytes, the key of the caller (RK), then the key to register (SARK)."
        TD_Ioctl._scsi(device, struct.pack(">BBBxxIx", TD_Ioctl.PR_OUT, action, kind, 24), data=key + newKey + b"\0" * 8)

    @staticmethod
    def _guarded(operation: str, device: str, work):
        """`work()`, with every refusal of the driver as a TD_Error that says what it is and what a step answers."""
        try:
            return work()
        except OSError as e:
            code: int = TD_Ioctl.exitCode(e.errno or 0)
            if isinstance(e, SCSI_Refused) and e.status == TD_Ioctl.RESERVATION_CONFLICT:
                code = TD_Ioctl.RESERVED
            if operation == "rewind" and e.errno == errno.EIO:
                code = TD_Ioctl._whyNotReady(device) or code
            raise TD_Error(code, operation + " " + device + ": " + errno.errorcode.get(e.errno or 0, "") + " " + str(e.strerror or e)) from e
        except ValueError as e:
            raise TD_Error(1, operation + " " + device + ": " + str(e)) from e

    @staticmethod
    def _open(device: str) -> int:
        return os.open(device, os.O_RDONLY | os.O_NONBLOCK)

    @staticmethod
    def _operate(operation: str, device: str) -> None:
        fd: int = TD_Ioctl._open(device)
        try:
            for op, count in TD_Ioctl.OPERATIONS[operation]:
                fcntl.ioctl(fd, TD_Ioctl.MTIOCTOP, struct.pack("hi", op, count))
        finally:
            os.close(fd)

    @staticmethod
    def _status(device: str) -> dict:
        fd: int = TD_Ioctl._open(device)
        try:
            answer: bytearray = bytearray(48)
            fcntl.ioctl(fd, TD_Ioctl.MTIOCGET, answer)
        finally:
            os.close(fd)
        _type, _resid, dsreg, gstat, _er, _file, _block = struct.unpack("lllllii", answer)
        return {
            "noTape": bool(gstat & TD_Ioctl.GMT_DR_OPEN),
            "writeProtect": bool(gstat & TD_Ioctl.GMT_WR_PROT),
            "beginOfTape": bool(gstat & TD_Ioctl.GMT_BOT),
            "online": bool(gstat & TD_Ioctl.GMT_ONLINE),
            "density": dsreg >> 24 & 0xFF,
            "blocksize": dsreg & 0xFFFFFF,
        }

    @staticmethod
    def _whyNotReady(device: str) -> int:
        """
        The exit code for a rewind that was refused with EIO, 0 if it is an ordinary error. The sense of the drive decides if it has
        one we know. If it says nothing, the driver answers neither "ready" nor "no tape" while the drive loads or unloads (measured:
        10 s and 6 s on an LTO-3): that is `NOT_READY`.
        """
        try:
            answer: dict = TD_Ioctl.ready(device)
        except OSError:
            answer = {}
        code: int = TD_Ioctl.explain(answer)
        if code or answer.get("ready"):
            return code
        try:
            status: dict = TD_Ioctl._status(device)
        except OSError:
            return 0
        return TD_Ioctl.NOT_READY if not status["online"] and not status["noTape"] else 0

    @staticmethod
    def _scsi(device: str, cdb: bytes, size: int = 0, data: bytes = b"", timeoutMs: int = TIMEOUT_MS) -> bytes:
        """
        A SCSI command on the tape device (ioctl SG_IO), `size` bytes are read or `data` is written. Raises OSError with
        the reason if the kernel, the HBA or the drive refuses it.
        """
        direction: int = TD_Ioctl.DXFER_FROM_DEV if size else TD_Ioctl.DXFER_TO_DEV if data else TD_Ioctl.DXFER_NONE
        buffer = ctypes.create_string_buffer(data if data else size or 1, len(data) or size or 1)
        command = ctypes.create_string_buffer(cdb, len(cdb))
        sense = ctypes.create_string_buffer(64)
        header = SG_Header(interface_id=ord("S"), dxfer_direction=direction, cmd_len=len(cdb), mx_sb_len=len(sense),
                           dxfer_len=len(data) or size, dxferp=ctypes.cast(buffer, ctypes.c_void_p),
                           cmdp=ctypes.cast(command, ctypes.c_void_p), sbp=ctypes.cast(sense, ctypes.c_void_p), timeout=timeoutMs)
        fd: int = TD_Ioctl._open(device)
        try:
            fcntl.ioctl(fd, TD_Ioctl.SG_IO, header)
        finally:
            os.close(fd)
        if header.status or header.host_status or header.driver_status & 0x0F:
            raise SCSI_Refused("SCSI command 0x%02x refused: status 0x%02x, host 0x%02x, driver 0x%02x, sense %s" %
                               (cdb[0], header.status, header.host_status, header.driver_status, sense.raw[:header.sb_len_wr].hex()),
                               sense.raw[:header.sb_len_wr], header.status)
        return buffer.raw[:size - header.resid] if size else b""

