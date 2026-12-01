import json

from flask.wrappers import Response as BaseResponse


class Response(BaseResponse):

    """A Flask response that can describe itself. See docs/backend/Response.md."""

    def _asdict(self) -> dict:
        return {"response_body": self.get_data(as_text=True), "mimetype": self.mimetype, "status_code": self.status_code}

    def __str__(self) -> str:
        return json.dumps(self._asdict(), indent=2)
