import json

from backend.Job import Job
from backend.Log import Log
from backend.Response import Response
from backend.Version import Version


class Host:

    """
    #### === HOST =============================================================

    The logic behind the REST API. Every request ends up here, every public method answers with a `Response`
    that the REST server hands out as it is. The last one is kept in `response`, except those of `heartbeat()` (polled all the
    time) and `log()` (big).

    | `Host.`                 | Description                                                                             |
    |-------------------------|-----------------------------------------------------------------------------------------|
    | `response`              | the last answer, status 0 before the first                                              |
    | `heartbeat()`           | 200, empty                                                                              |
    | `version()`             | 200, `Version._asdict()` as JSON                                                        |
    | `setThreadlimit(count)` | 200, sets `Job.limit`; 400 if `count` is not between 1 and the threads of the host      |
    | `debug()`               | 418, nothing to debug; with `Host.DEBUG` 400, the place to try something out            |
    | `log(after)`            | 200, `Log.entries()` with a number above `after` as JSON; 400 if `after` is no number   |
    """

    DEBUG: bool = False

    def __init__(self) -> None:
        self.response: Response = Response(response="", mimetype="text/plain", status=0)

    def _asdict(self) -> dict:
        return {"last_response": self.response._asdict()}

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)

    def heartbeat(self) -> Response:
        return self._text(200, "")

    def version(self) -> Response:
        return self._answer(Response(response=json.dumps(Version._asdict()), mimetype="application/json", status=200))

    def setThreadlimit(self, count: int) -> Response:
        threads: int = Job.DEFAULT_THREADLIMIT
        if not 1 <= count <= threads:
            return self._answer(self._text(400, f"ThreadLimit out of range, 1 to {threads}! Currently: {Job.limit}"))
        Log.get("REST").info("thread limit %d -> %d", Job.limit, count)
        Job.limit = count
        return self._answer(self._text(200, f"ThreadLimit set: {count} of {threads}"))

    def debug(self) -> Response:
        if Host.DEBUG:      # THIS is the entry point
            return self._answer(self._text(400, ""))
        return self._answer(self._text(418, "No Bugs found"))

    def log(self, after: str = "0") -> Response:
        try:
            number: int = int(after)
        except ValueError:
            return self._text(400, "after is no number")
        return Response(response=json.dumps(Log.entries(number)), mimetype="application/json", status=200)

    @staticmethod
    def _text(status: int, text: str) -> Response:
        return Response(response=text, mimetype="text/plain", status=status)

    def _answer(self, response: Response) -> Response:
        "keeps it and returns this very one: requests run in threads, `self.response` may be another one's a moment later"
        self.response = response
        return response
