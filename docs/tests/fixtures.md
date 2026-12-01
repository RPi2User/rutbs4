# fixtures

`tests/fixtures.py`: what the tests are made of.

| Helper | |
|--------|---|
| `tempdir(cls)` | a directory that is removed when the test class is done |
| `raw(path, size, seed)` | a file of `size` bytes from a seeded generator: the same bytes every run |
| `digest(path, algorithm)` | the expected checksum, made by Python, not by `openssl` |
| `blankToc(drive, fingerprint)` | the `BLANK` TOC a formatted tape begins with |
| `FakeTapeDrive` | a `TapeDrive` that asks nobody |

`FakeTapeDrive`: the device is a regular file that must exist (`dd` runs with `conv=nocreat`); every `Write()`
truncates it, so it holds one tape file. `rewindCommand` / `ejectCommand` replace the ioctls with a shell command,
which serves as a template (every step gets its own `Command`). Without them the ioctl steps are queued but never
run. It reads nothing from the host's sysfs (a host with a real drive of the same name broke tests that did), never
reserves, and its tape is what `tapeOverride()` says.

`UT_ReadJob` adds `FakeTape`, a directory with one file per tape file in queue order, for tests that need several
tape files.
