# Examples

A trailing TOC of a write of two files (3 MiB and 1 MiB, one in a sub directory), made by the current code with
`make_examples.py`. Paths, host name, serial and fingerprint are placeholders.

| File | Content |
|------|---------|
| [toc_sealed.json](toc_sealed.json) | as it is on tape: clear text header, body encrypted with the passphrase `example passphrase` |
| [toc_opened.json](toc_opened.json) | the same after `TableOfContent.open()`, as the TOC library keeps it after a restore: every key in clear text |

To make them again: `python3 docs/examples/make_examples.py docs/examples` from the repository root (needs
`openssl`). Key, IV, salt and timings differ on every run.
