import json
from enum import Enum

from backend.CartridgeMemory import CartridgeMemory
from backend.TD_Ioctl import TD_Ioctl
from backend.TapeType import TapeType

class E_Tape(Enum):
    NO_TAPE = 0
    WRITE_PROTECT = 1
    ONLINE = 2
    UNKNOWN = 3         # the drive does not tell, a rewind will (see TapeDrive)
    NOT_READY = 4       # the drive is not ready: it loads or unloads a tape, or has a fault
    UNLOADED = 5        # a cartridge is in the drive, but unloaded (after an eject, until it is taken out): `TapeDrive.Load()`

class Tape():

    """
    The cartridge in a drive: its `TapeType` and its state, kept in software. The steps of the drive tell it what
    happened (`rewound()`, `loaded()`, `moved()`); only a rewind puts it at its begin. See docs/backend/Tape.md.
    """

    def __init__(self, type: TapeType | None = None, write_protect: bool = False, blocksize: str = "128K") -> None:
        self.type: TapeType = type or TapeType()
        self.write_protect: bool = write_protect and type is not None
        self.begin_of_tape: bool = False
        self.blocksize: str = blocksize
        self.override: bool = False
        self.cartridgeMemory: CartridgeMemory = CartridgeMemory()      # TapeDrive gives it the device; read on request

        if type is None:
            self.state: E_Tape = E_Tape.NO_TAPE
        else:
            self.state = E_Tape.WRITE_PROTECT if write_protect else E_Tape.ONLINE

    @staticmethod
    def of(status: dict, sense: int = 0) -> "Tape":
        """The tape the driver describes (`TD_Ioctl.status()`); `sense` tells an empty drive from an unloaded one."""
        if status["noTape"]:
            return Tape()
        if not status["online"]:
            tape: Tape = Tape()
            tape.state = {TD_Ioctl.NO_MEDIUM: E_Tape.NO_TAPE, TD_Ioctl.UNLOADED: E_Tape.UNLOADED}.get(sense, E_Tape.NOT_READY)
            return tape
        tape = Tape(TapeType.detect(status["density"]), status["writeProtect"])
        tape.begin_of_tape = status["beginOfTape"]
        return tape

    def rewound(self) -> None:
        "A rewind went well: the tape is at its begin, and there is a tape."
        self.begin_of_tape = True
        self._present()

    def loaded(self) -> None:
        "A load went well: there is a tape, but only a rewind says it is at its begin (the driver is unsure after a load, measured)."
        self.begin_of_tape = False
        self._present()

    def moved(self) -> None:
        "Something was written or read."
        self.begin_of_tape = False

    def _present(self) -> None:
        if self.state in {E_Tape.UNKNOWN, E_Tape.NO_TAPE, E_Tape.NOT_READY, E_Tape.UNLOADED}:   # it could be rewound or loaded
            self.state = E_Tape.ONLINE

    def refusal(self) -> str:
        "Why a job cannot start with this tape, `\"\"` if it can. An `UNKNOWN` tape is no reason to refuse."
        return {E_Tape.NO_TAPE: "No tape in the drive",
                E_Tape.NOT_READY: "The drive is not ready: loading or unloading a tape, or a fault",
                E_Tape.UNLOADED: "The cartridge in the drive is not loaded"}.get(self.state, "")

    def _asdict(self) -> dict:
        return {
            "state": self.state.name,
            "type": self.type._asdict(),
            "write_protect": self.write_protect,
            "begin_of_tape": self.begin_of_tape,
            "override": self.override,
            "blocksize": self.blocksize,
            "cartridge_memory": self.cartridgeMemory._asdict(),
        }

    def __str__(self):
        return json.dumps(self._asdict(), indent=2)
