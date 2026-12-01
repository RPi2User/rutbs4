# rest/ (archived)

`rest/Host.py`, `rest/Response.py`, `rest/rbs_backend.py`, `rest/UT_Host.py`: the REST layer of the previous
generation, kept unchanged as the reference for what is still to be ported.

They import the package `tbk`, which no longer exists, so nothing here can be imported or run, and the test runner
does not look into this directory. The current server is [tbkd](../tbkd.md) with [Host](../backend/Host.md).

Ported: the greeting and every path below `/host`. Not ported: the paths below `/drive/<alias>` (status, TOC,
read, write, rewind, eject, abort). `rest/README.md` says the same; this directory goes away once everything is ported.
