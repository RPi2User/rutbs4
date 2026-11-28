"""Test fixtures, made at run time in a temporary directory that is removed after the test class."""
import hashlib
import os
import random
import shutil
import tempfile
import unittest


def tempdir(cls: type[unittest.TestCase]) -> str:
    "A new directory, removed when the class is done"
    path: str = tempfile.mkdtemp(prefix="tbkd-ut-")
    cls.addClassCleanup(shutil.rmtree, path, True)
    return path


def raw(path: str, size: int, seed: int = 1) -> str:
    "A file of `size` bytes, always the same for the same seed"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(random.Random(seed).randbytes(size))
    return path


def digest(path: str, algorithm: str) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, algorithm).hexdigest()
