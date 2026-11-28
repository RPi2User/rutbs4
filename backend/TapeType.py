import json
from enum import Enum, auto

class E_TapeType(Enum):
    UNKNOWN = auto()    # a tape whose density nobody knows
    CUSTOM = auto()     # set by hand (the override), with the capacity and rate the operator gives
    LTO_1 = auto()
    LTO_2 = auto()
    LTO_3 = auto()
    LTO_4 = auto()
    LTO_5 = auto()
    LTO_6 = auto()
    LTO_7 = auto()
    LTO_7_M8 = auto()   # LTO-7 type M (M8): an LTO-8 cartridge written with the LTO-7 density
    LTO_8 = auto()
    LTO_9 = auto()
    LTO_10 = auto()

class TapeType:

    """#### === TapeType ======================================================
    What a kind of tape is: its capacity, its ideal transfer rate and the SCSI density code the drive reports for it.
    The data of the LTO generations is prepared, `TapeType.of(E_TapeType.LTO_8)`; the drive hands out the density,
    `TapeType.detect(0x5E)`.

    | `TapeType.`          | Description                                                       |
    |----------------------|-------------------------------------------------------------------|
    | `type`               | `E_TapeType`                                                      |
    | `native_capacity`    | bytes, uncompressed, 0 if unknown                                 |
    | `native_rate`        | ideal (native) transfer rate in bytes per second, 0 if unknown    |
    | `density`            | SCSI density code of the medium, 0 if unknown                     |
    | `of(type)`           | the prepared data of a type                                       |
    | `detect(density)`    | the type with this density code, `UNKNOWN` if there is none       |
    | `custom(capacity, rate)` | a type of your own                                            |
    """

    # type: (capacity in bytes, rate in bytes per second, density code). The codes of LTO-3 and LTO-8 are checked on drives,
    # the others are from the specification. LTO-10 has no code here yet.
    DATA: dict = {
        E_TapeType.LTO_1:    (100 * 10**9,  15 * 10**6, 0x40),
        E_TapeType.LTO_2:    (200 * 10**9,  40 * 10**6, 0x42),
        E_TapeType.LTO_3:    (300 * 10**9,  80 * 10**6, 0x44),
        E_TapeType.LTO_4:    (800 * 10**9, 120 * 10**6, 0x46),
        E_TapeType.LTO_5:    (1500 * 10**9, 140 * 10**6, 0x58),
        E_TapeType.LTO_6:    (2500 * 10**9, 160 * 10**6, 0x5A),
        E_TapeType.LTO_7:    (6 * 10**12,  300 * 10**6, 0x5C),
        E_TapeType.LTO_7_M8: (9 * 10**12,  300 * 10**6, 0x5D),
        E_TapeType.LTO_8:    (12 * 10**12, 360 * 10**6, 0x5E),
        E_TapeType.LTO_9:    (18 * 10**12, 400 * 10**6, 0x60),
        E_TapeType.LTO_10:   (30 * 10**12, 400 * 10**6, 0),
    }

    def __init__(self, type: E_TapeType = E_TapeType.UNKNOWN, native_capacity: int = 0, native_rate: int = 0, density: int = 0):
        self.type: E_TapeType = type
        self.native_capacity: int = native_capacity
        self.native_rate: int = native_rate
        self.density: int = density

    @staticmethod
    def of(type: E_TapeType) -> "TapeType":
        return TapeType(type, *TapeType.DATA.get(type, (0, 0, 0)))

    @staticmethod
    def detect(density: int) -> "TapeType":
        for type, data in TapeType.DATA.items():
            if data[2] and data[2] == density:
                return TapeType.of(type)
        return TapeType()

    @staticmethod
    def custom(native_capacity: int, native_rate: int = 0) -> "TapeType":
        return TapeType(E_TapeType.CUSTOM, native_capacity, native_rate)

    def _asdict(self) -> dict:
        return {
            "type": self.type.name,
            "native_capacity": self.native_capacity,
            "native_rate": self.native_rate,
            "density": self.density,
        }

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)
