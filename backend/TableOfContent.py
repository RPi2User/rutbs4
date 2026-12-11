import json
import os
import platform
import re
import tempfile
import uuid

from typing import List
from datetime import datetime
from enum import Enum

from backend.CartridgeMemory import CartridgeMemory
from backend.Checksum import ChecksumType
from backend.Command import Command
from backend.Encryption import Encryption, E_Mode
from backend.Job import Job
from backend.TapeDrive import TapeDrive
from backend.Folder import Folder
from backend.Version import Version

class TOC_State(Enum):
    IDLE = 0        # first TOC: the plan, nothing finished (no write is running while it is sealed)
    COMPLETE = 1    # trailing TOC: everything is on the tape
    FAILED = 2      # trailing TOC of a failed job
    BLANK = 3       # the only TOC of a freshly formatted tape: it has an identity and no files (see Fingerprint)
    CANCELLED = 4   # the only TOC of a tape whose write was cancelled: no files, it hides what was written

class TOC_WrongPassphrase(Exception):
    pass

class TOC_Header:

    """The clear text part of a TOC. It never holds key material: the drive is reduced to vendor, model, serial."""

    FORMAT: str = Version.NAME

    def __init__(self, tapeDrive: TapeDrive, threadCount: int, fingerprint: str = "",
                 bodyCipher: E_Mode = E_Mode.AES256CTR):
        self.version: int = Version.word()
        self.fingerprint: str = fingerprint or str(uuid.uuid4())
        self.state: TOC_State = TOC_State.IDLE
        self.timeStamp = datetime.now().isoformat(timespec="seconds")
        self.hostname = platform.node()
        self.threadCount = threadCount
        self.blocksize: str = tapeDrive.blocksize
        self.bodyCipher: E_Mode = bodyCipher
        self.drive: dict = {
            "vendor": tapeDrive.vendor,
            "model": tapeDrive.model,
            "serial": tapeDrive.serial,
        }
        self.tape: dict = {
            "type": tapeDrive.tape.type.type.name,
            "native_capacity": tapeDrive.tape.type.native_capacity,
        }

    def _asdict(self)-> dict:
        data = {
            "format": self.FORMAT,
            "version": self.version,
            "fingerprint": self.fingerprint,
            "state": self.state.name,
            "created": self.timeStamp,
            "hostname": self.hostname,
            "thread_count": self.threadCount,
            "blocksize": self.blocksize,
            "drive": self.drive,
            "tape": self.tape,
            "body_cipher": self.bodyCipher.name,
        }
        return data

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)


class TableOfContent:

    """
    The TOC: `{"header": {...}, "body": ...}`, the body encrypted with the passphrase of the tape (or plain after
    `removeEncryption()`). Leading TOC without checksum values, trailing TOC with them. See docs/backend/TableOfContent.md.
    """

    CIPHER_DEADLINE_MS: int = 60000     # the whole TOC goes through openssl, it can be big
    DIRECTORY_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*")      # a fingerprint that may name a directory of the library

    def __init__(self, folder: Folder, header: TOC_Header) -> None:
        self.folder: Folder = folder    # all files below the input directory, in tape order
        self.header: TOC_Header = header
        self.sealed: str = ""

    def removeEncryption(self) -> None:
        """
        The unencrypted request: the body cipher and the encryption of every file become NONE,
        the keys are dropped. Has to run before the job is queued (the queue decides which phases
        a file needs) and before the first seal().
        """
        if self.sealed:
            raise RuntimeError("The TOC is sealed already")
        self.header.bodyCipher = E_Mode.NONE
        self.folder.removeEncryption()

    def _body(self, checksums: bool = True) -> dict:
        folder: dict = self.folder._asdict()
        if not checksums:
            for file in folder["files"]:
                file["cksum"]["value"] = ""         # which of them is known by now depends on timing: none
        return {"folder": folder}

    def _asdict(self) -> dict:
        """Everything in clear text, keys included. For tests and debugging only, never for the tape."""
        return {"header": self.header._asdict(), **self._body()}

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)

    # CIPHER
    # The passphrase goes to openssl through the environment, the plain body through stdin:
    # neither shows up in `ps` and no plain text file is left behind.
    @staticmethod
    def _openssl(mode: E_Mode, decrypt: bool, passphrase: str, data: bytes) -> bytes:
        cmd: str = (Encryption.MODE_CMD[mode] + ("-d" if decrypt else "-e") +
                    " -a -A -pass env:" + Encryption.KEY_ENV)
        # raw: the answer comes back as hex, so any bytes survive
        # secret: what a decryption puts out holds the keys of all files, the registry is read through the API
        result: Command = Job.Run(Command(cmd, raw=True, env={Encryption.KEY_ENV: passphrase}, stdin=data, secret=decrypt),
                                  TableOfContent.CIPHER_DEADLINE_MS)
        if result.exitCode != 0:
            why: str = bytes.fromhex(result.stderr[0]).decode(errors="replace") if result.stderr else ""    # raw: hex
            raise TOC_WrongPassphrase("openssl failed: " + " ".join(result.status_msg + [why]).strip())
        return bytes.fromhex(result.stdout[0]) if result.stdout else b""

    # WRITE
    def seal(self, passphrase: str = "", checksums: bool = True) -> str:
        if self.header.bodyCipher is E_Mode.NONE:
            if passphrase:
                raise ValueError("A plain TOC takes no passphrase")
            self.sealed = json.dumps({"header": self.header._asdict(), "body": self._body(checksums)}, indent=2)
            return self.sealed

        if not passphrase:
            raise ValueError("A passphrase is required to seal the TOC")

        body: bytes = json.dumps(self._body(checksums)).encode()
        encrypted: bytes = self._openssl(self.header.bodyCipher, False, passphrase, body)

        self.sealed = json.dumps({"header": self.header._asdict(), "body": encrypted.decode()}, indent=2)
        return self.sealed

    @staticmethod
    def empty(tapeDrive: TapeDrive, fingerprint: str, state: TOC_State) -> "TableOfContent":
        "A TOC without files, in clear text: BLANK after a format, FAILED where a cancelled write began. A new fingerprint if none is given."
        header: TOC_Header = TOC_Header(tapeDrive, Job.limit, fingerprint)
        header.state = state
        with tempfile.TemporaryDirectory() as empty:
            toc: TableOfContent = TableOfContent(Folder(empty, ChecksumType.NONE, E_Mode.NONE), header)
        toc.removeEncryption()
        return toc

    @staticmethod
    def fingerprintOf(memory: CartridgeMemory) -> str:
        "the fingerprint a cartridge carries in its chip, `\"\"` if it cannot be read, is empty or holds what cannot be one"
        return memory.fingerprint if memory.known and TableOfContent.DIRECTORY_NAME.fullmatch(memory.fingerprint) else ""

    # THE LIBRARY
    @staticmethod
    def keep(directory: str, text: str, kind: str) -> str:
        """
        Stores a TOC in the library as `<directory>/<fingerprint>/<YYYYMMDD_hhmmss>.<kind>.json`, mode 0600; returns the path.
        ValueError: no TOC, or a fingerprint that cannot name a directory; OSError: not written.
        """
        header: dict = TableOfContent.readHeader(text)
        fingerprint: str = str(header.get("fingerprint", ""))
        if not TableOfContent.DIRECTORY_NAME.fullmatch(fingerprint):
            raise ValueError("The fingerprint " + repr(fingerprint) + " cannot name a directory of the library")
        stamp: str = datetime.fromisoformat(header["created"]).strftime("%Y%m%d_%H%M%S")
        folder: str = os.path.join(directory, fingerprint)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        path: str = os.path.join(folder, stamp + "." + kind + ".json")
        fd: int = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(path + ".tmp", path)         # never half a TOC in the library
        return path

    @staticmethod
    def stopped(directory: str, header: dict) -> str:
        """
        What the library of this host knows against the write that made the TOC with `header`, `""` if nothing: it
        holds the leading TOC of that write but no trailing one (the write was stopped), or a FAILED trailing one.
        A tape written elsewhere is not known here. Only the leading TOC of a write (IDLE) has a trailing one: a BLANK
        or CANCELLED TOC is the only one on its tape.
        """
        fingerprint: str = str(header.get("fingerprint", ""))
        if header.get("state") != TOC_State.IDLE.name or not directory or not TableOfContent.DIRECTORY_NAME.fullmatch(fingerprint):
            return ""
        try:
            stamp: str = datetime.fromisoformat(header["created"]).strftime("%Y%m%d_%H%M%S")
        except (KeyError, TypeError, ValueError):
            return ""
        kept = lambda kind: os.path.join(directory, fingerprint, stamp + "." + kind + ".json")
        if not os.path.exists(kept("leading")):
            return ""
        trailing: str = next((kept(k) for k in ("trailing", "trailing.plain") if os.path.exists(kept(k))), "")
        if not trailing:
            return "the write of this tape did not end: the TOC library holds its leading TOC, but no trailing one"
        try:
            with open(trailing) as f:
                state: str = str(TableOfContent.readHeader(f.read()).get("state"))
        except (OSError, ValueError):
            return ""
        return "the job that wrote this tape failed: its trailing TOC in the TOC library says so" if state == TOC_State.FAILED.name else ""

    # READ
    @staticmethod
    def readHeader(text: str) -> dict:
        document: dict = json.loads(text)
        if document.get("header", {}).get("format") != TOC_Header.FORMAT:
            raise ValueError("Not a tbkd TOC")
        return document["header"]

    @staticmethod
    def open(text: str, passphrase: str = "") -> dict:
        """Header and body as dicts; TOC_WrongPassphrase if the body cannot be read. A plain TOC needs no passphrase."""
        header: dict = TableOfContent.readHeader(text)
        mode: E_Mode = E_Mode[header["body_cipher"]]
        if mode is E_Mode.NONE:
            return {"header": header, "body": json.loads(text)["body"]}
        try:
            plain: bytes = TableOfContent._openssl(mode, True, passphrase, json.loads(text)["body"].encode())
            return {"header": header, "body": json.loads(plain)}
        except (TOC_WrongPassphrase, ValueError) as e:  # json.JSONDecodeError and UnicodeDecodeError are ValueErrors
            raise TOC_WrongPassphrase("Wrong passphrase or damaged TOC") from e

    @staticmethod
    def differences(first: dict, last: dict) -> List[str]:
        """
        What two opened TOCs (leading, trailing) disagree on, apart from state, results and command log. Checksum values
        are compared only if the first has them. Empty: the same tape, the same files.
        """
        out: List[str] = []

        for key in sorted(set(first["header"]) | set(last["header"])):
            if key != "state" and first["header"].get(key) != last["header"].get(key):
                out.append("header." + key + ": " + str(first["header"].get(key)) + " <> " + str(last["header"].get(key)))

        a: dict = first["body"]["folder"]
        b: dict = last["body"]["folder"]
        for key in ("path", "encryption_type"):
            if a.get(key) != b.get(key):
                out.append("folder." + key + ": " + str(a.get(key)) + " <> " + str(b.get(key)))
        if len(a["files"]) != len(b["files"]):
            out.append("folder has " + str(len(a["files"])) + " files in the first and " + str(len(b["files"])) + " in the last TOC")
            return out

        for x, y in zip(a["files"], b["files"]):
            name: str = "file " + str(x["id"]) + ": "
            fields: dict = {
                "id": (x["id"], y["id"]),
                "size": (x["size"], y["size"]),
                "path": (x["path"], y["path"]),
                "cksum.type": (x["cksum"]["type"], y["cksum"]["type"]),
                "encryption.mode": (x["encryption"]["mode"], y["encryption"]["mode"]),
                "key": (x["encryption"]["key"]["value"], y["encryption"]["key"]["value"]),
                "iv": (x["encryption"]["key"]["iv"], y["encryption"]["key"]["iv"]),
            }
            for field, (left, right) in fields.items():
                if left != right:
                    out.append(name + field + " differs")
            if x["cksum"]["value"] and x["cksum"]["value"] != y["cksum"]["value"]:
                out.append(name + "cksum.value differs")

        return out
