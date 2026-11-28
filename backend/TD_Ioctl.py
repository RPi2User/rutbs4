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
| `status(device)`                  | MTIOCGET: tape, write protect, begin of tape, density                |
| `serial(device)`                  | INQUIRY, VPD page 0x80                                               |
| `readAttributes(device)`          | The cartridge memory, the raw answer                                 |
| `writeAttributes(device, values)` | The cartridge memory: name, version, label                           |

Every function raises `TD_Error` (an `OSError`) if the driver refuses. Its `exitCode` is what a step says to `TapeDrive`:

| `exitCode`      | Meaning                                                       |
|-----------------|---------------------------------------------------------------|
| `NO_MEDIUM` 10  | no tape in the drive (ENOMEDIUM)                              |
| `BUSY` 11       | somebody else has the device open, e.g. a running dd (EBUSY)  |
| `NOT_READY` 12  | the drive loads or unloads a tape right now (EIO, and neither ready nor empty) |
| 1               | everything else                                               |

The device is opened with O_NONBLOCK: a normal open waits 2 minutes for a tape if there is none (`dd` does, too).
So a rewind answers at once and is the way to ask the drive whether it can take an order.

TOOD: mt-st does block until ejecting / rewinding is complete. Why does mt-st "know" that rewind/eject is complete?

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
import sys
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
    MTSETBLK: int = 20
    OPERATIONS: dict = {"rewind": [(MTREW, 1), (MTSETBLK, 0)], "eject": [(MTOFFL, 1)]}      # (operation, count)
    GMT_BOT: int = 0x40000000
    GMT_WR_PROT: int = 0x04000000
    GMT_ONLINE: int = 0x01000000
    GMT_DR_OPEN: int = 0x00040000   # no tape
    NO_MEDIUM: int = 10
    BUSY: int = 11
    NOT_READY: int = 12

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

# --- THE STEPS -----------------------------------------------------------------------------------

    @staticmethod
    def rewind(device: str) -> None:
        TD_Ioctl._guarded("rewind", device, lambda: TD_Ioctl._operate("rewind", device))

    @staticmethod
    def eject(device: str) -> None:
        TD_Ioctl._guarded("eject", device, lambda: TD_Ioctl._operate("eject", device))

# --- THE QUESTIONS -------------------------------------------------------------------------------

    @staticmethod
    def status(device: str) -> dict:
        """
        What the driver knows about the tape, MTIOCGET: `noTape`, `writeProtect`, `beginOfTape`, `density` (the
        SCSI density code of the medium, e.g. 0x44), `blocksize` (0 = variable). EBUSY if the drive works.
        """
        return TD_Ioctl._guarded("status", device, lambda: TD_Ioctl._status(device))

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
    def exitCode(number: int) -> int:
        return {errno.ENOMEDIUM: TD_Ioctl.NO_MEDIUM, errno.EBUSY: TD_Ioctl.BUSY}.get(number, 1)

# --- PRIVATE FUNCTIONS ---------------------------------------------------------------------------

    @staticmethod
    def _guarded(operation: str, device: str, work):
        """`work()`, with every refusal of the driver as a TD_Error that says what it is and what a step answers."""
        try:
            return work()
        except OSError as e:
            code: int = TD_Ioctl.exitCode(e.errno or 0)
            if operation == "rewind" and e.errno == errno.EIO and TD_Ioctl._notReady(device):
                code = TD_Ioctl.NOT_READY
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
    def _notReady(device: str) -> bool:
        """The driver answers neither "ready" nor "no tape": the drive loads or unloads (measured: 10 s and 6 s on an LTO-3)."""
        try:
            answer: dict = TD_Ioctl._status(device)
        except OSError:
            return False
        return not answer["online"] and not answer["noTape"]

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
            raise OSError(errno.EIO, "SCSI command 0x%02x refused: status 0x%02x, host 0x%02x, driver 0x%02x, sense %s" %
                          (cdb[0], header.status, header.host_status, header.driver_status, sense.raw[:header.sb_len_wr].hex()))
        return buffer.raw[:size - header.resid] if size else b""


def main(args: list) -> int:
    "The command line of the first steps; the Job queue does not use it any more once every caller calls the class"
    usage: dict = {"rewind": 2, "eject": 2, "readattr": 2, "writeattr": 5}
    if len(args) < 2 or args[0] not in usage or len(args) != usage[args[0]]:
        print("Usage: TD_Ioctl.py rewind|eject|readattr <device>, writeattr <device> <name> <version> <label>", file=sys.stderr)
        return 2
    operation, device = args[0], args[1]
    try:
        if operation == "readattr":
            answer: bytes = TD_Ioctl.readAttributes(device)
            for n in range(0, len(answer), 16):
                print(" %02x    %s" % (n, " ".join("%02x" % b for b in answer[n:n + 16])))
        elif operation == "writeattr":
            TD_Ioctl.writeAttributes(device, args[2:])
        else:
            getattr(TD_Ioctl, operation)(device)
    except TD_Error as e:
        print(e, file=sys.stderr)
        return e.exitCode
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
