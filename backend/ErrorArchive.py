import json
import uuid
from datetime import datetime
from typing import Any, Dict, List


class ErrorArchive:

    """
    #### === ERRORARCHIVE =====================================================

    Job lists that failed, kept in memory until somebody deletes them or tbkd restarts (see `Job`). A list that fails again for
    the same caller in the same way is the same error: it counts up, and the Entries are those of the last time. So a drive
    that fails at every heartbeat is one error, not thousands.

    | `ErrorArchive.`               | Description                                                                  |
    |-------------------------------|------------------------------------------------------------------------------|
    | `add(caller, entries, failed)`| a finished list with failed Entries, returns the id of its error             |
    | `list()`                      | all errors, the one that happened last at the end                            |
    | `delete(errorId)`, `clear()`  | removes one (False: there is none) or all (how many there were)              |

    An error: `id`, `caller`, `count`, `first`, `last`, `errors` (`action`, `affects`, `exit_code`, `message` of what failed) and `entries`.
    At most `KEEP` different errors are kept, the one that did not happen for the longest time goes first.
    """

    KEEP: int = 200

    def __init__(self) -> None:
        self._items: Dict[str, dict] = {}       # id -> error, ordered by the last time
        self._known: Dict[tuple, str] = {}      # what failed how, for whom -> id

    def add(self, caller: str, entries: List[Any], failed: List[Any]) -> str:
        ran: List[Any] = [e for e in failed if e.command.didRun or e.error] or failed      # the others only followed
        reasons: List[dict] = [{"action": e.action, "affects": e.affects, "exit_code": e.command.exitCode,
                                "message": self._message(e)} for e in ran]
        key: tuple = (caller, tuple(tuple(r.values()) for r in reasons))
        now: str = datetime.now().astimezone().isoformat(timespec="milliseconds")

        errorId: str = self._known.get(key, "") or str(uuid.uuid4())
        item: dict = self._items.pop(errorId, {"id": errorId, "caller": caller, "count": 0, "first": now, "errors": reasons})
        item.update(count=item["count"] + 1, last=now, entries=[e._asdict() for e in entries])
        self._items[errorId] = item             # at the end again
        self._known[key] = errorId
        while len(self._items) > self.KEEP:
            self.delete(next(iter(self._items)))
        return errorId

    def list(self) -> List[dict]:
        return [dict(item) for item in self._items.values()]

    def delete(self, errorId: str) -> bool:
        if self._items.pop(errorId, None) is None:
            return False
        self._known = {key: i for key, i in self._known.items() if i != errorId}
        return True

    def clear(self) -> int:
        count: int = len(self._items)
        self._items.clear()
        self._known.clear()
        return count

    @staticmethod
    def _message(entry: Any) -> str:
        "why: the failed `prepare`, else the last line of STDERR, else what Command says"
        if entry.error:
            return entry.error
        if entry.command.stderr:
            last: str = entry.command.stderr[-1]
            if entry.command.raw:
                last = bytes.fromhex(last).decode("utf-8", errors="replace")
            return last.strip()[-500:]
        return "; ".join(entry.command.status_msg)

    def _asdict(self) -> dict:
        return {"errors": self.list()}

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)
