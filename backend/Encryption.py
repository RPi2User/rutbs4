import json
import re
import secrets
from enum import Enum

from backend.Command import Command

class KeyLength(Enum):
    # aes does not allow larger keys
    short = 16     # 16 byte -> 128 Bit
    medium = 32    # 32 byte -> 256 Bit

class Key:

    def __init__(self, length: KeyLength = KeyLength.medium, value: str = "", iv: str = "", empty: bool = False):
        """
        Without `value` and `iv` a new random pair is made. With them it is a key read back from a TOC.
        `empty=True` is no key at all, for files that are not encrypted.
        """
        self.length: KeyLength = length

        if empty:
            self.value: str = ""
            self.iv: str = ""
            return

        if value:
            self.value: str = value     # the pair comes from the TOC
            self.iv: str = iv
            # It comes from a tape and ends up in a command: nothing but hex digits is accepted
            if not self._isHex(self.value, self.length.value) or not self._isHex(self.iv, 16):
                raise ValueError("[ERROR] Key or IV from the TOC is not valid")
            return

        self.value = secrets.token_hex(length.value)
        self.iv = secrets.token_hex(16)

    @staticmethod
    def _isHex(text: str, size: int) -> bool:
        "`size` bytes as hex digits"
        return isinstance(text, str) and re.fullmatch(r"[0-9a-fA-F]{" + str(size * 2) + "}", text) is not None

    def _asdict(self) -> dict:
        data = {
            "length": self.length.name,
            "value": self.value,
            "iv": self.iv
        }
        return data

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)

class E_Mode(Enum):
    NONE = 0        # nothing is encrypted, encrypt() and decrypt() do nothing
    AES128CBC = 1
    AES256CBC = 2
    AES128CTR = 3
    AES256CTR = 4

class Encryption:

    """
    How a file is encrypted: a mode and a key. It makes no commands of its own: it gives the program that sits in a pipe,
    `tape write: openssl ... < file | dd of=/dev/nst0`, `tape read: dd if=/dev/nst0 | openssl ... -d > file`.
    No encrypted copy of a file exists anywhere, so no disk space is needed for it.

    | `Encryption.`      | Description                                                                   |
    |--------------------|-------------------------------------------------------------------------------|
    | `filter(decrypt)`  | The program: standard input to standard output. `""` for `E_Mode.NONE`       |
    | `env`              | The key for it, in the environment so it is not visible in `ps`              |
    """

    KEY_ENV: str = "TBKD_KEY"  # openssl reads the key from the environment, so it is not visible in `ps`

    MODE_CMD = {
        E_Mode.AES128CBC: "openssl aes-128-cbc -pbkdf2 ",
        E_Mode.AES256CBC: "openssl aes-256-cbc -pbkdf2 ",
        E_Mode.AES128CTR: "openssl aes-128-ctr -pbkdf2 ",
        E_Mode.AES256CTR: "openssl aes-256-ctr -pbkdf2 ",
    }

    def __init__(self, key: Key, mode: E_Mode = E_Mode.AES256CBC):
        self.key = key
        self.mode = mode

    def filter(self, decrypt: bool = False) -> str:
        if self.mode is E_Mode.NONE:
            return ""
        return (self.MODE_CMD[self.mode] + ("-d" if decrypt else "-e") + " -iv " + Command.quote(self.key.iv) +
                " -pass env:" + self.KEY_ENV)

    @property
    def env(self) -> dict:
        return {} if self.mode is E_Mode.NONE else {self.KEY_ENV: self.key.value}

    def _asdict(self) -> dict:
        data = {
            "mode": self.mode.name,
            "key": self.key._asdict(),
        }
        return data

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)
