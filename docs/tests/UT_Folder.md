# UT_Folder

`tests/UT_Folder.py` tests [Folder](../backend/Folder.md). Needs `openssl`.

| Test | Scenario | Why |
|------|----------|-----|
| `AA_collectsFiles`, `AB_ownKeyPerFile` | every file is collected with its own key and its own commands | one key per file |
| `AC_oddFileNames` | spaces and single quotes; the key appears in no command | |
| `AD_recursiveAndOrdered` | sub directories are scanned; largest first, then by path; ids start at 1 | the tape order is the TOC order |
| `AE_noEncryptedCopy` | the original stays, nothing else is created | |
| `AF_incompleteScan` | a directory that cannot be read refuses the folder | the files below it would be missing on a `COMPLETE` tape |
| `AG_nothingIsLeftOut` | a symlink, pipe, socket or device, or a name that cannot be taken, refuses the folder | nothing is left out without a word |
| `BA_singleFileRoundtrip` | one file end to end through the job queue on a fake drive | |
| `CA_chainStructure` | per file: checksum, then write in one `pipefail` pipe, depending on it | |
| `CB_noChecksumNoEncryption` | no checksum, no encryption: the write reads the plain file and depends on nothing | |
| `DA_failedFileAbortsWrite` | a file that vanished fails, the files after it never run | a write stops at the first failure |
