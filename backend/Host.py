import json

from backend.Log import Log
from backend.Response import Response
from backend.Version import Version


class Host:

    """
    #### === HOST =============================================================

    The logic behind the REST API. Every request ends up here, every public method answers with a `Response`
    that the REST server hands out as it is. The last one is kept in `response`.

    | `Host.`      | Description                                                                             |
    |--------------|-----------------------------------------------------------------------------------------|
    | `response`   | the last answer, status 0 before the first                                              |
    | `version()`  | 200, `Version._asdict()` as JSON                                                        |
    | `log(after)` | 200, `Log.entries()` with a number above `after` as JSON; 400 if `after` is no number   |
    """

    def __init__(self) -> None:
        self.response: Response = Response(response="", mimetype="text/plain", status=0)

    def _asdict(self) -> dict:
        return {"last_response": self.response._asdict()}

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)

    def version(self) -> Response:
        return self._answer(Response(response=json.dumps(Version._asdict()), mimetype="application/json", status=200))

    def log(self, after: str = "0") -> Response:
        try:
            number: int = int(after)
        except ValueError:
            return self._answer(Response(response="after is no number", mimetype="text/plain", status=400))
        return self._answer(Response(response=json.dumps(Log.entries(number)), mimetype="application/json", status=200))

    def _answer(self, response: Response) -> Response:
        "keeps it and returns this very one: requests run in threads, `self.response` may be another one's a moment later"
        self.response = response
        return response
