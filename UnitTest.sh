#!/bin/bash
# All tests, from the repository root. Exit code != 0 if any test fails.
cd "$(dirname "$0")" && exec python3 -m unittest discover -s tests -p 'UT_*.py' -t . "$@"
