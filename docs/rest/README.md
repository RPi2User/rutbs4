# rest/ (archived)

`rest/Host.py`, `rest/Response.py`, `rest/rbs_backend.py`, `rest/UT_Host.py`: the REST layer of the previous
generation, kept unchanged as the reference for what is still to be ported.

They import the package `tbk`, which no longer exists, so nothing here can be imported or run, and the test runner
does not look into this directory. The current server is [tbkd](../tbkd.md) with [Host](../backend/Host.md).

Ported: the greeting and every path below `/host`. The paths of a drive moved to `/host/drives/<drive>`, where
`<drive>` is the index of the drive in `/host/drives` instead of the alias `st0` (a dual-ported drive had two):

| Old | New | Why |
|-----|-----|-----|
| `GET /drive/` | `GET /host/drives` | it was the same |
| `GET /drive/<alias>`, `GET /drive/<alias>/status` | `GET /host/drives/<drive>` | the two were the same |
| `POST /drive/<alias>/eject`, `rewind` | `POST .../eject`, `rewind`, and `load` | 202 at once; the rewind waited for the drive |
| `POST /drive/<alias>/abort` | `POST .../cancel`, `abort` (planned) | ending a job cleanly and the emergency stop are two requests |
| `GET /drive/<alias>/toc/read` | `POST .../toc`, then `GET .../job` | reading the TOC moves the tape and is a job |
| `POST /drive/<alias>/read` | `POST .../restore`, then `GET .../job` | it held the request for the whole restore; the passphrase is asked after `toc` |
| `POST /drive/<alias>/write` | `POST .../write`, then `GET .../job` | it held the request for the whole write; block size and LTO generation come from drive and tape, not from the client |
| `POST /drive/<alias>/toc/create` | none | a plan of a write without the write; it would hold every key |
| `POST /drive/<alias>/toc/write` | none | a TOC is written by its job only; the old code said so itself |

New: `release`, `reserve`, `format`, `benchmark` and `GET .../job` (see [Host](../backend/Host.md)). The directory
goes away once `cancel` and `abort` are built.
