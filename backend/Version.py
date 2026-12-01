class Version:

    """
    The one version of backend, TOC format and cartridge memory, 16 bit: 4 bit major, 4 bit minor, 8 bit bugfix.
    See docs/backend/Version.md.
    """

    NAME: str = "tbkd"

    MAJOR: int = 4
    MINOR: int = 0
    BUGFIX: int = 0

    @staticmethod
    def _asdict() -> dict:
        return {"name": Version.NAME, "version": Version.text(), "word": Version.word()}

    @staticmethod
    def text() -> str:
        return f"{Version.MAJOR}.{Version.MINOR}.{Version.BUGFIX}"

    @staticmethod
    def word() -> int:
        return (Version.MAJOR << 12) | (Version.MINOR << 8) | Version.BUGFIX

    @staticmethod
    def fromWord(word: int) -> str:
        return f"{(word >> 12) & 0xF}.{(word >> 8) & 0xF}.{word & 0xFF}"
