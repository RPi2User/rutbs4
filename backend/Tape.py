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
    NOT_READY = 4       # the drive loads or unloads a tape right now
    UNLOADED = 5        # a cartridge is in the drive, but unloaded (after an eject, until it is taken out): `TapeDrive.Load()`

class Tape():

    """#### === Tape ==========================================================
    This Class represents a physical tape in a drive: what kind it is (`TapeType`) and what is going on with it.
    `Tape()` is no tape at all, `Tape(TapeType.of(E_TapeType.LTO_8))` a tape that can be written, and
    `Tape(TapeType.detect(density), write_protect=True)` one that cannot. `Tape.of(status)` is what the driver says.

    The state is kept in software: a drive tells little, so the steps tell the tape what happened to it (`rewound()`, `loaded()`,
    `moved()`), and only a rewind puts it at its begin.

    Another important property is the blocksize. This parameter tells the system the optimal
    fragmentation for any read / write operation. This property is dependent on the Tape (not the Drive)

    #### === PARAMETER ========================================================

    | Tape.            | Type   | Description                                    |
    |------------------|--------|------------------------------------------------|
    | type             | TapeType | Kind of tape: capacity, ideal rate, density  |
    | write_protect    | bool   | Prevents tape of being over-written            |
    | begin_of_tape    | bool   | runtime parameter to keep track of rewinding   |
    | override         | bool   | described by the operator: the drive is not asked again |
    | state            | E_Tape | Enum for basic state machine                   |
    | blocksize        | str    | Allows different blocksizes                    |
    | cartridgeMemory  | CartridgeMemory | The chip, read on request (a step of the queue) |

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
        """
        The tape that the driver describes (`TD_Ioctl.status()`). A drive that is neither ready nor empty loads or unloads, its
        density means nothing; `sense` (`TD_Ioctl.explain()`) tells if it is really empty or just not loaded. Not ready is all we know otherwise.
        """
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
                E_Tape.NOT_READY: "The drive is loading or unloading a tape",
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
