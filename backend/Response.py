import json

from flask.wrappers import Response as BaseResponse


class Response(BaseResponse):

    """
    #### === RESPONSE =========================================================

    A Flask response that can tell what it holds. `Host` makes it, the REST server only hands it out.

    | `Response.`  | Description                           |
    |--------------|---------------------------------------|
    | `_asdict()`  | body as text, mimetype and status code |
    """

    def _asdict(self) -> dict:
        return {"response_body": self.get_data(as_text=True), "mimetype": self.mimetype, "status_code": self.status_code}

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)
