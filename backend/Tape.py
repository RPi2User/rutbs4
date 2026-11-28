import json
from enum import Enum

from backend.CartridgeMemory import CartridgeMemory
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
    `Tape(TapeType.detect(density), write_protect=True)` one that cannot.

    Another important property is the blocksize. This parameter tells the system the optimal
    fragmentation for any read / write operation. This property is dependent on the Tape (not the Drive)

    #### === PARAMETER ========================================================

    | Tape.            | Type   | Description                                    |
    |------------------|--------|------------------------------------------------|
    | type             | TapeType | Kind of tape: capacity, ideal rate, density  |
    | write_protect    | bool   | Prevents tape of being over-written            |
    | begin_of_tape    | bool   | runtime parameter to keep track of rewinding   |
    | state            | E_Tape | Enum for basic state machine                   |
    | blocksize        | str    | Allows different blocksizes                    |
    | cartridgeMemory  | CartridgeMemory | The chip, read on request (a step of the queue) |

    """

    def __init__(self, type: TapeType | None = None, write_protect: bool = False, blocksize: str = "128K") -> None:
        self.type: TapeType = type or TapeType()
        self.write_protect: bool = write_protect and type is not None
        self.begin_of_tape: bool = False
        self.blocksize: str = blocksize
        self.cartridgeMemory: CartridgeMemory = CartridgeMemory()      # TapeDrive gives it the device; read on request

        if type is None:
            self.state: E_Tape = E_Tape.NO_TAPE
        else:
            self.state = E_Tape.WRITE_PROTECT if write_protect else E_Tape.ONLINE

    def _asdict(self) -> dict:
        return {
            "state": self.state.name,
            "type": self.type._asdict(),
            "write_protect": self.write_protect,
            "begin_of_tape": self.begin_of_tape,
            "blocksize": self.blocksize,
            "cartridge_memory": self.cartridgeMemory._asdict(),
        }

    def __str__(self):
        return json.dumps(self._asdict(), indent=2)
