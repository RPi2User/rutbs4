# Response

`backend/Response.py`: a Flask response that can describe itself.

## Purpose

`Host` answers every request with a `Response`; `tbkd.py` hands it out unchanged. Being a Flask response, it needs no
conversion in the route. `Host` keeps the last answer and shows it in `GET /host/status`, which needs `_asdict()`.

## How it works

A subclass of `flask.wrappers.Response`. `_asdict()` returns `response_body` (text), `mimetype` and `status_code`.
A JSON body is always `json.dumps()` of a dict, made by `Host`; `jsonify` is not used.

## Tests

Covered by [UT_Host](../tests/UT_Host.md) and [UT_AsDict](../tests/UT_AsDict.md).
