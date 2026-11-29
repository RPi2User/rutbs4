import json

from enum import Enum
from backend.Command import Command

class ChecksumState(Enum):
    CREATE = 1      # when a new checksum shall be calculated
    VALIDATE = 2    # when cross-checking the file integrity
    IDLE = 3        # when ALL_OKAY
    ERROR = 4       # when Checksum.cmd.exitCode != 0
    MISMATCH = 5    # when VALIDATING -> IDLE (but with cksum_old != cksum_current)

class ChecksumType(Enum):
    MD5 = 1
    SHA256 = 2
    SHA512 = 3
    NONE = 99

class Checksum:

    """
    #### === CHECKSUM =========================================================

    Checksum.__init__(file_path: str, type: ChecksumType = ChecksumType.SHA256, value: str = "", target_value: str = ""):
    - Requires
        - file_path like "./foo/bar/baz/mreow.txt" OR "/opt/env/secret.txt"
    - Accepts:
        - Custom Checksum Type: 
            - ChecksumType.SHA256
            - ChecksumType.SHA512
            - ChecksumType.MD5
            - ChecksumType.NONE
        - value: UNSAFE predefine value (useful to restore a known checksum)
        - target_value: Target value (needed for file validation)

    #### --- EXCEPTIONS -------------------------------------------------------

    **SystemError**:  
    Checksum validation. Raises a SystemError when target checksum value is empty.
    """

    def __init__(self, file_path: str, type: ChecksumType = ChecksumType.SHA256, value: str = "", target_value: str = ""):
        self.file_path: str = file_path
        self.value: str = value
        self.validation_target: str = target_value

        self.type: ChecksumType = type
        self.cmd: Command = Command("")     # create() and validate() make the Command that runs
        self.state : ChecksumState = ChecksumState.IDLE

    # --- PUBLIC FUNCTIONS ----------------------------------------------------

    def setType(self, target_type: ChecksumType) -> None:
        self.type = target_type

    def create(self):
        if self.state not in {ChecksumState.IDLE, ChecksumState.MISMATCH} or self.type is ChecksumType.NONE:
            return

        self.state = ChecksumState.CREATE
        # A new Command every time: the Job queue keeps finished Commands and refuses a second Add() of the same object
        self.cmd = Command(self.program(self.type) + " " + Command.quote(self.file_path))

    @staticmethod
    def program(type: ChecksumType) -> str:
        "The program that makes the checksum of a file or, without a file, of its standard input: `openssl sha256 -r`"
        return "openssl " + type.name.lower() + " -r"

    def inStream(self, cmd: Command) -> None:
        """
        The checksum is made by `cmd`, which has the bytes of the file in its standard input (the tape is read into the file and the
        checksum in one pipe). The target comes later (`validation_target`), the compare is the `_status()` after `cmd` has ended.
        """
        if self.state not in {ChecksumState.IDLE, ChecksumState.MISMATCH} or self.type is ChecksumType.NONE:
            return
        self.cmd = cmd
        self.state = ChecksumState.VALIDATE

    def validate(self, target: str) -> None:
        if self.state not in {ChecksumState.IDLE, ChecksumState.MISMATCH}:
            return

        if len(target) == 0:
            raise SystemError("[ERROR] Checksum validation: Target checksum empty!")

        self.validation_target = target
        self.create()

        self.state = ChecksumState.VALIDATE
        self._status()

    def validateLater(self) -> None:
        "Like `validate()`, but the target is not known yet: set `validation_target` before the command ends (a restore knows it from the last TOC)."
        if self.state not in {ChecksumState.IDLE, ChecksumState.MISMATCH}:
            return
        self.create()
        self.state = ChecksumState.VALIDATE

    def _status(self) -> None:
        self.cmd.status()   # refresh current state

        if self.cmd.running:
            return      # abort if running

        if not self.cmd.didRun:
            return      # abort if we never started

        if self.cmd.exitCode != 0 or len(self.cmd.stdout) == 0:  # Annoy user if error occured, be eff. write-protect
            self.state = ChecksumState.ERROR
            return

        match self.state:
            case ChecksumState.IDLE:
                    return # we don't care, cmd exited fine ($? != 0)
            case ChecksumState.CREATE:
                self._fin_create()
            case ChecksumState.VALIDATE:
                if self.validation_target:      # a restore knows it only from the last TOC, the stream may be done before
                    self._fin_validate()

    def _fin_create(self) -> None:
        self.value = self.cmd.stdout[0].split()[0]
        self.state = ChecksumState.IDLE

    def _fin_validate(self) -> None:
        self.value = self.cmd.stdout[0].split()[0]

        if self.value != self.validation_target:
            self.state = ChecksumState.MISMATCH
        else:
            self.state = ChecksumState.IDLE

    def _asdict(self) -> dict:
        self._status()
        data = {
            "type" : self.type.name,
            "state" : self.state.name,
            "path": self.file_path,
            "value" : self.value,
        }

        if len(self.validation_target) != 0: # add target value if necessary
            data.update({"target_value": self.validation_target}) 

        data.update({"command": self.cmd._asdict()}) # type: ignore
        return data

    def __str__(self):
        return json.dumps(self._asdict(), indent=2)
