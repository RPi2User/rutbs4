# UT_TableOfContent

`tests/UT_TableOfContent.py` tests [TableOfContent](../backend/TableOfContent.md). Needs `openssl`.

| Test | Scenario | Why |
|------|----------|-----|
| `AA_headerFields` | version, fingerprint, state, and no key material in the header | the header is readable by anybody holding the tape |
| `AB_fingerprintCanBeGiven` | a given fingerprint is kept, else a random one | |
| `B_roundTrip` | seal and open: key and IV of every file come back | the keys exist only in the TOC |
| `BB_firstTocHasNoChecksums` | the leading TOC has no checksum values, the trailing one has; `differences()` accepts that | |
| `C_wrongPassphrase` | wrong or empty passphrase, a foreign document | a wrong passphrase must be told apart from a broken tape |
| `D_headerWithoutPassphraseAndTrailingState` | the header reads without passphrase; the state changes for the trailing TOC | the operator sees which tape it is before typing the passphrase |
| `E_library` | path `<dir>/<fingerprint>/<stamp>.<kind>.json`, the text unchanged, mode 0600; a fingerprint cannot leave the library | the fingerprint comes from a tape |
| `EB_stopped` | the library knows a write that was stopped (its leading TOC, no trailing one) and one that failed (a `FAILED` trailing one); nothing for a write it does not know, a `COMPLETE` one, no library, a fingerprint that cannot name a directory, the single TOC of a format or a cancelled write | an aborted write leaves no trailing TOC, and nothing is seeked to find out |
| `F_removeEncryption` | a plain TOC: no keys, no passphrase to seal or open | |
| `G_secretsStayOutOfTheJobRegistry` | passphrase and plain body go through `openssl` but never into the job registry | the registry is readable through the API |
