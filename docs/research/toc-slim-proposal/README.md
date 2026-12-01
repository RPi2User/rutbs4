# Slim TOC proposal

The TOC on tape holds the complete objects, every command with its output included (see
[docs/examples/toc_opened.json](../../examples/toc_opened.json)). It is often called too verbose for a person who
opens it. This proposal keeps only what a restore needs: per file `id`, `relPath`, `size`, `mtime`, `mode`, checksum,
cipher, key and IV, with modification time and permissions added so a restore can set them.

- [toc_plain.json](toc_plain.json): the proposal, body readable.
- [toc_tape.json](toc_tape.json): the same TOC as it would be stored; passphrase `correct horse battery staple`.

Not implemented. The header layout of the proposal predates the current one (`tape.lto-version`).
