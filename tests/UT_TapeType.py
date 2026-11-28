import json
import unittest

# Module imports
from backend.TapeType import E_TapeType, TapeType

class UT_TapeType(unittest.TestCase):

    """_summary_
    Tests A:
        - AA: prepared data of a type
        - AB: detect() finds every type by its density code, an unknown code is UNKNOWN
        - AC: custom
        - AD: every LTO type has capacity and rate, the data is never shared
        - AE: JSON
    """

    def test_AA_of(self) -> None:
        t: TapeType = TapeType.of(E_TapeType.LTO_3)
        self.assertEqual((t.type, t.native_capacity, t.native_rate, t.density), (E_TapeType.LTO_3, 300 * 10**9, 80 * 10**6, 0x44))
        m8: TapeType = TapeType.of(E_TapeType.LTO_7_M8)
        self.assertEqual((m8.native_capacity, m8.density), (9 * 10**12, 0x5D))
        self.assertEqual(TapeType.of(E_TapeType.UNKNOWN).native_capacity, 0)
        print(".A_OF")

    def test_AB_detect(self) -> None:
        for density, name in ((0x40, "LTO_1"), (0x44, "LTO_3"), (0x58, "LTO_5"), (0x5C, "LTO_7"), (0x5D, "LTO_7_M8"), (0x5E, "LTO_8"), (0x60, "LTO_9")):
            self.assertEqual(TapeType.detect(density).type.name, name)
        for density in (0x00, 0x99):
            self.assertEqual(TapeType.detect(density).type, E_TapeType.UNKNOWN)
        print("B_DETECT")

    def test_AC_custom(self) -> None:
        t: TapeType = TapeType.custom(512, 10)
        self.assertEqual((t.type, t.native_capacity, t.native_rate, t.density), (E_TapeType.CUSTOM, 512, 10, 0))
        self.assertEqual(TapeType.custom(1).native_rate, 0)
        print("C_CUSTOM")

    def test_AD_complete(self) -> None:
        for type in E_TapeType:
            if type.name.startswith("LTO_"):
                t: TapeType = TapeType.of(type)
                self.assertGreater(t.native_capacity, 0, type.name)
                self.assertGreater(t.native_rate, 0, type.name)
        a: TapeType = TapeType.of(E_TapeType.LTO_8)
        a.native_capacity = 1
        self.assertEqual(TapeType.of(E_TapeType.LTO_8).native_capacity, 12 * 10**12)
        print("D_COMPLETE")

    def test_AE_asdict(self) -> None:
        t: TapeType = TapeType.of(E_TapeType.LTO_8)
        self.assertEqual(json.loads(str(t)), {"type": "LTO_8", "native_capacity": 12 * 10**12, "native_rate": 360 * 10**6, "density": 0x5E})
        self.assertEqual(t._asdict(), json.loads(str(t)))
        print("E_ASDICT")

if __name__ == '__main__':
    unittest.main()
